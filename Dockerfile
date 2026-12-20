# Fixed assets inventory solution: production image.
#
# Everything the app stores (the SQLite databases and uploaded images) lives
# under /data. Mount a volume there, or it is lost when the container is
# replaced:
#
#   docker run -p 8000:8000 -v asset-registry-data:/data \
#     -e ADMIN_EMAIL=you@example.com -e ADMIN_PASSWORD='at least 12 characters' \
#     -e APP_BASE_URL=https://assets.example.com \
#     ghcr.io/andris-k/ai-hackaton:latest
#
# See "Running in production" in README.md for all settings.

FROM python:3.10-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    APP_ENV=production \
    DATABASE_PATH=/data/app.db \
    UPLOADS_DIR=/data/uploads \
    PORT=8000

WORKDIR /srv/asset-registry

# Dependencies first, so a code change doesn't reinstall them.
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY app ./app

# Run as an unprivileged user that owns only the data folder.
RUN useradd --system --uid 10001 --no-create-home appuser \
    && mkdir -p /data/uploads \
    && chown -R appuser /data
USER appuser
VOLUME ["/data"]

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\", \"8000\")}/healthz', timeout=4)" || exit 1

# --proxy-headers: behind a host's HTTPS proxy, links and secure cookies use the real address.
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT} --proxy-headers --forwarded-allow-ips='*'"]
