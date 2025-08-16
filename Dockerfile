FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
WORKDIR /app
COPY . /app
RUN python -m pip install -U pip && pip install --no-cache-dir -r requirements.txt
RUN python -c "import compileall,sys; sys.exit(0 if compileall.compile_dir('/app', quiet=1) else 1)"
CMD ["gunicorn","-c","gunicorn.conf.py","app:app"]
