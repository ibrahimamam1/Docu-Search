# DocuSearch — Document Intelligence & Hybrid Search Workspace

A knowledge platform built with **React (TypeScript)**, **FastAPI (Async)**, **ARQ + Redis**, **PostgreSQL + pgvector**, and **MinIO / S3-compatible object storage**.

## Features

- Organize documents into isolated workspaces with role-based access control.
- Support PDF, DOCX, Markdown, and TXT documents.
- SHA-256-based document deduplication.
- Perform natural-language queries across documents.
- Layout-aware text extraction with inline citations linked directly to exact source passages and PDF locations.
- Multiple retrieval strategies: Vector, Lexical, and Hybrid search.
- Retrieval-Augmented Generation (RAG) with context-aware conversational history.
- Automatic personal workspace provisioning and multi-tenant access control.

## Live Demo

- **Web App**: [https://docu-search2.vercel.app](https://docu-search2.vercel.app) *(Click **Try Demo Workspace** to explore pre-indexed documents, hybrid search, and live PDF citation highlighting)*
- **API Docs**: [https://docu-search.onrender.com/docs](https://docu-search.onrender.com/docs)

> **Note:** Hosted on Render's free tier, so the first request after 15 minutes of inactivity may take ~50 seconds while the backend wakes up.

## Architecture

```mermaid
flowchart LR
  UI["React + Vite + PDF.js"] -->|Presigned PUT/GET| S3["MinIO / Backblaze B2"]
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
