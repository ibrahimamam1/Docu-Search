FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HF_HOME=/tmp/hf \
    FASTEMBED_CACHE_PATH=/tmp/fastembed \
    PORT=7860 \
    RUN_EMBEDDED_WORKER=true

WORKDIR /app

COPY pyproject.toml ./
COPY app ./app
COPY alembic ./alembic
COPY alembic.ini ./
COPY eval ./eval
COPY start.sh ./start.sh

RUN pip install --no-cache-dir . && chmod +x /app/start.sh

EXPOSE 7860

CMD ["./start.sh"]
