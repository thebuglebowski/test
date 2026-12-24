# syntax=docker/dockerfile:1
FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    MEDDATA_DATA_DIR=/data \
    MEDDATA_OUTPUT_DIR=/output \
    MEDDATA_HOST=0.0.0.0 \
    MEDDATA_PORT=8000

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app

# data (collector state, uploads, processed) and output (exports) volumes
VOLUME ["/data", "/output"]

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8000/api/health || exit 1

CMD ["uvicorn", "app.api_routes:app", "--host", "0.0.0.0", "--port", "8000"]
