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

## 100% Free Production Deployment Guide

Every service in this stack has a zero-cost tier with no credit card or paid AI key required:

1. **PostgreSQL + `pgvector` — [Neon](https://neon.tech) (Free Tier: 0.5 GB)**
   - Enable pgvector (`CREATE EXTENSION IF NOT EXISTS vector;` runs automatically via Alembic `0001_enable_pgvector`).
   - Use the asyncpg DSN format: `postgresql+asyncpg://USER:PASS@HOST/DB?ssl=require`.
2. **Redis — [Upstash](https://upstash.com) (Free Tier)**
   - Copy the `rediss://...` TLS URL into `REDIS_URL`.
3. **Object Storage — [Cloudflare R2](https://developers.cloudflare.com/r2/) (Free Tier: 10 GB/month, 0 egress fees)**
   - Create a private bucket, add a CORS rule allowing your frontend origin (`GET`, `PUT`, `HEAD`), and set `S3_ENDPOINT_URL`, `S3_PUBLIC_ENDPOINT_URL`, `S3_ACCESS_KEY`, `S3_SECRET_KEY`, and `S3_BUCKET`.
4. **FastAPI API & ARQ Worker — [Render](https://render.com) or [Koyeb](https://www.koyeb.com) Free Web Service**
   - Build from `backend/Dockerfile`.
   - Set `ENVIRONMENT=production`, a strong `JWT_SECRET_KEY`, and `FRONTEND_ORIGIN=https://your-app.vercel.app`.
   - Note on free single-container memory (512 MB): set `EMBEDDING_PROVIDER=fastembed` (`BAAI/bge-small-en-v1.5` ONNX runs on CPU with small footprint) or `LLM_PROVIDER=gemini` / `groq` (free tiers at Google AI Studio / Groq) — or leave `LLM_PROVIDER=extractive` for zero-API-key grounded answers.
5. **React Frontend — [Vercel](https://vercel.com) or [Cloudflare Pages](https://pages.cloudflare.com) (Free Tier)**
   - Root directory: `frontend`, build command: `npm run build`, output directory: `dist`.
   - Set `VITE_API_BASE_URL=https://your-backend-url.onrender.com/api/v1`.
