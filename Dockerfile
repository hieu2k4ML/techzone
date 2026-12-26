# Backend (FastAPI + LangGraph). Build: docker build -t techzone-api .
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
# ffmpeg: tách frame video bằng chứng (app/evidence); curl: healthcheck
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /srv
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY alembic.ini ./
COPY migrations ./migrations
COPY app ./app
COPY evals ./evals
COPY scripts ./scripts
COPY data ./data

# chạy bằng user thường; thư mục ghi được chỉ còn data/ (ảnh / bằng chứng khi STORAGE_BACKEND=local, nhật ký JSONL khi không có DB)
RUN useradd --system --uid 10001 --home /srv app \
    && mkdir -p data/media data/evidence data/runtime && chown -R app:app data
USER app

EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=3s --start-period=60s --retries=3 CMD curl -fsS http://127.0.0.1:8000/health/live || exit 1
# --proxy-headers: IP thật của khách từ Caddy (rate limit theo IP). Cổng 8000 không mở ra ngoài, chỉ Caddy gọi được.
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers ${WEB_CONCURRENCY:-2} --proxy-headers --forwarded-allow-ips='*' --no-access-log --timeout-graceful-shutdown 20"]
