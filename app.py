from __future__ import annotations
import io, zipfile, uuid, pathlib
from typing import Dict, Any, Optional, List
from fastapi import FastAPI, UploadFile, Form
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from fastapi.middleware.cors import CORSMiddleware

from recipegen.parsers import parse_recipe_pdf
from recipegen.units import normalize_volume_to_grams
from recipegen import nutrition as nutrition_mod
import recipegen.usda as usda

app = FastAPI()
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_headers=["*"], allow_methods=["*"])

@app.get("/health")
def health():
    return {"ok": True}

@app.get("/", response_class=HTMLResponse)
def index():
    return "<h1>Recipe Site Builder</h1><p>POST /build with your assets .zip</p>"

@app.post("/build")
async def build(
    assets: UploadFile,
    site_base_url: str = Form("https://example.netlify.app"),
    slug: str = Form("my-recipe"),
    title: str = Form("My Recipe"),
    image_alt: str = Form("Recipe photo"),
    usda_key: Optional[str] = Form(None)
):
    # Expect a zip containing: recipe.pdf, an image (jpg/png/webp), and optional YAMLs in /data
    tmp = pathlib.Path(f"/tmp/build-{uuid.uuid4().hex}")
    tmp.mkdir(parents=True, exist_ok=True)
    raw = tmp / "raw.zip"
    raw.write_bytes(await assets.read())
    with zipfile.ZipFile(raw, "r") as zf:
        zf.extractall(tmp)

    recipe_pdf = next(iter(list(tmp.glob("**/*recipe*.pdf")) or list(tmp.glob("**/*.pdf"))), None)
    if not recipe_pdf:
        return JSONResponse({"error": "No recipe PDF found in upload."}, status_code=400)
    data = parse_recipe_pdf(recipe_pdf)

    # Compute grams + per-ingredient macros
    results: List[Dict[str, Any]] = []
    for ing in data["ingredients"]:
        name = ing["name"]
        amt, unit = ing["amount"], ing["unit"]
        grams = normalize_volume_to_grams(name, amt, unit) if (amt is not None and unit) else None

        per100 = nutrition_mod.override_per100(name) or (usda.search_per100g(name, api_key=usda_key) if usda_key else None)
        results.append({"name": name, "amount": amt, "unit": unit, "grams": grams, "per100": per100})

    # Summaries
    def val(d, k): return (d or {}).get(k) or 0.0
    totals = {"calories":0.0,"fat_g":0.0,"carbs_g":0.0,"fiber_g":0.0,"protein_g":0.0}
    for r in results:
        if r["grams"] and r["per100"]:
            ratio = float(r["grams"]) / 100.0
            totals["calories"] += ratio * val(r["per100"], "calories")
            totals["fat_g"]    += ratio * val(r["per100"], "fat_g")
            totals["carbs_g"]  += ratio * val(r["per100"], "carbs_g")
            totals["fiber_g"]  += ratio * val(r["per100"], "fiber_g")
            totals["protein_g"]+= ratio * val(r["per100"], "protein_g")
    totals = {k: round(v, 1) for k, v in totals.items()}
    totals["net_carbs_g"] = round(max(totals["carbs_g"] - totals["fiber_g"], 0.0), 1)

    # Build static files
    out = tmp / "site"
    (out / "assets").mkdir(parents=True, exist_ok=True)

    # Image
    img = None
    for ext in ("*.jpg","*.jpeg","*.png","*.webp"):
        found = list(tmp.glob(f"**/{ext}"))
        if found:
            img = found[0]; break
    img_tag = ""
    if img:
        target = out / "assets" / f"{slug}{img.suffix.lower()}"
        target.write_bytes(img.read_bytes())
        img_tag = f"<img src='assets/{slug}{img.suffix.lower()}' alt='{image_alt}' style='max-width:100%;height:auto'/>"

    # HTML
    html = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{title}</title>
  <meta name="description" content="{title} keto recipe">
  <link rel="canonical" href="{site_base_url.rstrip('/')}/{slug}/">
  <style>body{{font-family:system-ui,-apple-system,Arial;max-width:720px;margin:2rem auto;padding:0 1rem}} .macros span{{display:inline-block;min-width:9ch}}</style>
</head>
<body>
  <h1>{title}</h1>
  {img_tag}
  <section class="macros">
    <h2>Macros (full recipe)</h2>
    <p><span>Calories:</span> {totals['calories']}</p>
    <p><span>Fat (g):</span> {totals['fat_g']}</p>
    <p><span>Carbs (g):</span> {totals['carbs_g']}</p>
    <p><span>Fiber (g):</span> {totals['fiber_g']}</p>
    <p><span>Net Carbs (g):</span> {totals['net_carbs_g']}</p>
    <p><span>Protein (g):</span> {totals['protein_g']}</p>
  </section>
  <h2>Ingredients</h2>
  <ul>
  {''.join(f"<li>{(ing['amount'] or '')} {(ing['unit'] or '')} {ing['name']}</li>" for ing in data['ingredients'])}
  </ul>
  <h2>Instructions</h2>
  <ol>
  {''.join(f"<li>{step}</li>" for step in data['instructions'])}
  </ol>
</body>
</html>"""
    (out / "index.html").write_text(html, encoding="utf-8")

    # Return zip
    zip_bytes = io.BytesIO()
    with zipfile.ZipFile(zip_bytes, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in out.rglob("*"):
            zf.write(p, p.relative_to(out).as_posix())
    zip_bytes.seek(0)
    return StreamingResponse(zip_bytes, media_type="application/zip", headers={"Content-Disposition": f"attachment; filename={slug}.zip"})
