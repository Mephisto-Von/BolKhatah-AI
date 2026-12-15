# BolKhata AI API image.
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app

# Non-root user. /data holds bolkhata.db and backups/ (a volume in compose).
RUN useradd --create-home --uid 1000 bolkhata \
    && mkdir -p /data \
    && chown -R bolkhata:bolkhata /data /app
USER bolkhata

EXPOSE 8000

# One worker: SQLite and the in-process backup thread need a single process.
# --no-proxy-headers: the app reads X-Forwarded-For itself, and only from the
# addresses in TRUSTED_PROXY_HOSTS. Uvicorn must not rewrite the client IP.
CMD ["python", "-m", "uvicorn", "app.main:app", \
     "--host", "0.0.0.0", "--port", "8000", \
     "--workers", "1", "--no-proxy-headers"]
