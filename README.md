# DocuSearch — Document Intelligence & Hybrid Search Workspace

A multi-tenant knowledge platform built with **React (TypeScript)**, **FastAPI (Async)**, **ARQ + Redis**, **PostgreSQL + pgvector**, and **MinIO / S3-compatible object storage**. Designed to run and deploy **100% free**.

## Architecture

```mermaid
flowchart LR
  UI["React + Vite + PDF.js"] -->|Presigned PUT/GET| S3["MinIO / Cloudflare R2"]
  UI -->|REST + SSE POST| API["FastAPI Async API"]
  API -->|SQL + HNSW + GIN| PG["PostgreSQL + pgvector"]
  API -->|Enqueue & Pub/Sub| RD["Redis"]
  RD --> WK["ARQ Ingestion Worker"]
  WK -->|Download & Parse| S3
  WK -->|Chunks + Embeddings| PG
```

## Retrieval Evaluation Benchmark

Measured via `backend/eval/evaluate_retrieval.py` (`BAAI/bge-small-en-v1.5` 384-dim embeddings + PostgreSQL `tsvector` + Reciprocal Rank Fusion `k=60`) across **30 ground-truth queries** on **5 multi-page technical PDFs**:

| Mode | Hit Rate@5 | MRR@5 | Avg Latency (ms) |
| --- | ---: | ---: | ---: |
| Vector-Only (`pgvector` HNSW) | 100.0% | 0.953 | 12.41 |
| Lexical-Only (`GIN` `ts_rank_cd`) | 100.0% | 0.936 | 2.94 |
| **Hybrid (RRF)** | **100.0%** | **0.950** | **13.97** |

Re-run locally:
```bash
cd backend
DEBUG=false .venv/bin/python -m eval.evaluate_retrieval
```

## Quickstart (Full Stack via Docker Compose)

```bash
cp .env.example .env
docker-compose up --build
```
- Frontend UI: `http://localhost:5173` (click **Try Demo Workspace** to explore 3 pre-indexed docs immediately)
- API Docs: `http://localhost:8000/docs`
- Health Check: `http://localhost:8000/health`

## Local Development (Hot Reload)

```bash
# 1. Start backing infrastructure
docker-compose up -d postgres redis minio

# 2. Run API
cd backend && .venv/bin/alembic upgrade head && .venv/bin/uvicorn app.main:app --reload

# 3. Run ARQ ingestion worker
cd backend && .venv/bin/arq app.worker.WorkerSettings

# 4. Run React UI
cd frontend && npm run dev
```

## Running Tests & Linting

```bash
# Backend
cd backend && .venv/bin/ruff check . && .venv/bin/pytest -v

# Frontend
cd frontend && npm test && npm run build
```

## 100% Free Production Deployment Guide (No Credit Card Required)

Every service in this stack runs permanently at **$0/month without entering a credit card**:

1. **PostgreSQL + `pgvector` — [Neon](https://neon.tech)**
   - Create a free project (`pgvector` is built in; Alembic runs `CREATE EXTENSION IF NOT EXISTS vector` automatically).
   - Copy the standard connection string (`postgresql://...`). The backend automatically normalizes `postgresql://` and `?sslmode=require` for `asyncpg`.
2. **Redis — [Upstash](https://upstash.com)**
   - Create a free Redis database and copy the `rediss://...` TLS URL into `REDIS_URL`.
3. **Object Storage (S3) — [Backblaze B2](https://www.backblaze.com/cloud-storage)**
   - Create a private bucket and an App Key with Read/Write access to that bucket.
   - Note the S3 Endpoint (e.g. `https://s3.us-west-004.backblazeb2.com`) and region (`us-west-004`).
   - Under **Bucket Settings → CORS Rules**, allow `PUT`, `GET`, `HEAD` from your Vercel origin (`https://your-app.vercel.app`).
4. **Backend API + ARQ Worker — [Hugging Face Spaces](https://huggingface.co/spaces) (Docker Space, 16 GB RAM Free)**
   - Create a new **Docker** Space (public, blank template).
   - Push only the `backend/` folder to your Space using Git subtree:
     ```bash
     git remote add hf https://huggingface.co/spaces/<YOUR_HF_USER>/<YOUR_SPACE_NAME>
     git subtree push --prefix backend hf main
     ```
   - In the Space **Settings → Variables and Secrets**, add:
     - Secrets: `DATABASE_URL`, `REDIS_URL`, `S3_ACCESS_KEY`, `S3_SECRET_KEY`, `JWT_SECRET_KEY`, and optionally `GEMINI_API_KEY` or `GROQ_API_KEY`
     - Variables: `ENVIRONMENT=production`, `DEBUG=false`, `S3_ENDPOINT_URL`, `S3_PUBLIC_ENDPOINT_URL`, `S3_BUCKET`, `S3_REGION`, `FRONTEND_ORIGIN=https://your-app.vercel.app`, `EMBEDDING_PROVIDER=fastembed`, `LLM_PROVIDER=auto`
   - Wait for `/health` at `https://<YOUR_HF_USER>-<YOUR_SPACE_NAME>.hf.space/health` to return `{"status": "healthy"}`.
5. **React Frontend — [Vercel](https://vercel.com)**
   - Import the GitHub repo, set **Root Directory** to `frontend`, and add:
     - `VITE_API_BASE_URL=https://<YOUR_HF_USER>-<YOUR_SPACE_NAME>.hf.space/api/v1`
   - Deploy and copy your Vercel URL back into HF Spaces' `FRONTEND_ORIGIN` variable.
