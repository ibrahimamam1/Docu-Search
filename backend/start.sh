#!/bin/sh
set -e

alembic upgrade head

if [ "${RUN_EMBEDDED_WORKER:-true}" = "true" ]; then
  arq app.worker.WorkerSettings &
fi

exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-7860}"
