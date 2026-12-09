# Vellum cloud server. Built by GitHub Actions and published to ghcr.io.
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TZ=Europe/London \
    CASEBOOK_DATA=/data/data CASEBOOK_KEY_FILE=/secrets/casebook.key CASEBOOK_CONFIG=/data/config.json \
    CASEBOOK_BACKUP_DIR=/data/backups CASEBOOK_MODELS=/data/models CASEBOOK_HTTPS=1 CASEBOOK_CLOUD=1
RUN apt-get update && apt-get install -y --no-install-recommends \
      tesseract-ocr tesseract-ocr-eng libreoffice-writer-nogui fonts-dejavu tzdata \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt requirements-cloud.txt ./
RUN pip install --no-cache-dir -r requirements.txt -r requirements-cloud.txt
# the browser the meeting notetaker uses to join Google Meet calls
ENV PLAYWRIGHT_BROWSERS_PATH=/opt/browsers
RUN python -m playwright install --with-deps chromium && chmod -R a+rX /opt/browsers
COPY app ./app
COPY static ./static
COPY cloud_server.py ./
ARG VERSION=dev
RUN echo "$VERSION" > /app/version.txt && useradd -r -u 1000 casebook && mkdir -p /data /secrets && chown casebook /data /secrets
USER casebook
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/api/setup-needed')"
CMD ["python", "cloud_server.py"]
