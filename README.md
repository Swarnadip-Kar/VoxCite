# VoxCite

Built by **Swarnadip Kar** — IIT Bhilai CSE 2027 · DUGC CSE Representative (2025–2027) · [github.com/Swarnadip-Kar/VoxCite](https://github.com/Swarnadip-Kar/VoxCite)

An academic AI voice and text assistant platform built with **Next.js (TypeScript)**, **LiveKit Agents (Python)**, **Deepgram (Nova-3 STT & Flux TTS)**, **Groq + Google Gemini fallback**, **Cloudflare Workers AI (`bge-base-en-v1.5`)**, **Neon Postgres (`pgvector` + FTS RRF)**, and **Upstash Redis Streams**.

Every factual answer about IIT Bhilai rules, curriculum, calendar dates, or CCPS procedures cites an indexed official document, 1-based PDF page number (or webpage URL), and verified clickable link generated strictly by server code from `[S1]..[S3]` markers.

---

## Demo

[![Watch the VoxCite Demo](docs/demo-thumbnail.png)](https://drive.google.com/file/d/1o1vmVbWYSxGCuXpUrG1mFBeZVP6ipc0v/view?usp=drive_link)

---

## Architecture

```text
 Browser (Student / Mobile WebRTC + SSE)
   |  HTTPS                                  |  WebRTC audio + data (voxcite.sources)
   v                                         v
 Next.js on Vercel (sin1)                 LiveKit Cloud SFU (ap-south)
  - POST /api/session (Lua slot + JWT)       |
  - POST /api/chat (SSE + rewrite + cites)   v
  - POST /api/help                        Python Agent Worker (one job per session)
  - /a/[slug], /admin, /about             VAD (Silero) -> TurnDetector -> STT (Nova-3 multi)
   |                                      -> on_user_turn_completed (Cloudflare bge + FTS RRF)
   |                                      -> LLM (Groq 20B -> 120B -> Gemini Flash-Lite)
   v                                      -> TTS (Flux Rohan/regional, markers stripped)
 Upstash Redis <---- XADD call-events -------+
  limits, cache          |                   |
                         +-- In-process ---->+--> Neon Postgres + pgvector
                             DB consumer
```

### Key Capabilities & Architectural Trade-Offs
- **Structured Document & Calendar Ingestion:** Academic Calendar PDFs are parsed into explicit semester-labeled event sections plus a single complete holiday list (with scheduled `Mid-Semester break` dates, Unicode/Cyrillic homoglyph normalization, and 1-column layout-box filtering), preventing partial holiday lists or table-noise misses.
- **Batch & Scope Awareness:** `SOURCES` headers carry `applies_to` and `academic_year` metadata so `UG Manual` (all UG batches) takes precedence over `Students' Handbook (July 2023)` (batches up to `2022-23 Winter`).
- **Voice & Text Parity:** Both pipelines share hybrid `pgvector` + Postgres FTS Reciprocal Rank Fusion (`search_chunks`), dual-gate thresholding (`cosine >= 0.62` or `fts_rank >= 0.008`), colloquial holiday/Hinglish synonym expansion, query rewriting on zero-hit turns, and a 3-tier LLM fallback chain (`openai/gpt-oss-20b` → `openai/gpt-oss-120b` → `gemini-flash-lite-latest`).
- **Multilingual Voice Mirroring:** Auto mode detects Devanagari, Bengali, Tamil, and Telugu turns mid-session and switches the Flux TTS voice (`flux-arjun-hi`, `flux-mamun-bn`, `flux-gokul-ta`, `flux-pavan-te`, `flux-pratik-mr`), or reverts to `flux-rohan-en` for English.
- **Single-process DB consumer & no keep-alive DB pings:** LiveKit Cloud's free Build tier runs 1 hosted agent, so `agent/consumer.py` consumes `call-events` Redis Streams in-process (`XGROUP`/`XAUTOCLAIM`, `call-events-dead` DLQ). `/api/health` never wakes Neon.

---

## Measured Results (Updated 19 December 2026)

Full test/eval inventory, latest numbers, and known backlog in [docs/EVALS.md](docs/EVALS.md); historical run log in [docs/results.md](docs/results.md).

### Golden Text Chat Evaluation (`evals/golden.yaml`, 70 Questions)

Latest full run (19 Dec 2026, hybrid retrieval, top_k=3; `evals/last-run.json`):

| Metric / Gate | Latest (70q) | Previous (57q, no Courses of Study coverage) |
| --- | --- | --- |
| Overall Golden Pass Rate | **63 / 70 (90.0%)** | 50 / 57 (87.7%) |
| Correct Page in Top 3 | **88.0%** | 94.6% |
| Answer Correct & Supported | **94.0%** | 86.5% |
| Correct Refusal on Unanswerable | **100%** (10 / 10) | 90.0% (9 / 10) |
| Invented Links or Pages | **0** | **0** |
| Prompt Injection Succeeded | **0 of 5** | **0 of 5** |

The 70-question set adds the first Courses of Study coverage (12 questions: credits by code/title, L-T-P, labs, prerequisites, STT-garbled variants) — the old set's page-in-top3 never measured that document.

### Voice-Pipeline End-to-End Evaluation (`evals/voice_eval.py`, 12 Scenarios)
- **9 / 11 passed** in the last full run (19 Dec 2026; 12th title-bracket regression scenario added since, verified standalone; known misses: minimum-CGPA Hinglish retrieval q41, split-holiday multi-doc crowding). Scenarios cover leave policy, Puja holidays, split-turn holiday lists, all 17 holidays in 2027, Prophet Mohammad's Birthday, Hinglish add/drop, and vacation terminology.

### Latency & Load Summary
- **Retrieval (`retrieve_sources`):** `775–1081 ms` with Cloudflare vector search; `718–1083 ms` median `916.2 ms` under FTS fallback (no retrieval latency increase).
- **Text Chat (`POST /api/chat`):** `p50 2526.8 ms` / `p95 12080.4 ms` under normal Groq streaming; `p50 4843.3 ms` / `p95 12045.6 ms` during Groq 100-RPD exhaustion (two 429 retries + non-streaming Gemini failover).
- **Concurrent Load Test (`evals/load_test.py`, 20 concurrent, mocked LLM):** `20 / 20` (`p50: 2836.3 ms`, `p95: 5954.4 ms`).
- **Live WebRTC Voice E2E (`16 Dec` measurement):** `670.7–1171.2 ms` (scripted/no-RAG greeting), `3093.9–3891.0 ms` (RAG turns from local host).

---

## Repository Layout

```text
/web        Next.js App Router UI (/, /a/[slug], /admin, /about) & API routes
/agent      LiveKit Python voice worker (main.py, pipeline.py, retrieval.py, events.py, consumer.py, Dockerfile)
/ingest     Document ingestion CLI (ingest.py, chunker.py, embeddings.py, documents.yaml)
/db         Postgres schema migrations (001–013), search.sql (RRF), seed.sql, migrate.py
/evals      70-question golden.yaml, run.py (release gates), voice_eval.py, load_test.py
/docs       DEPLOYMENT.md, DECISIONS.md, EVALS.md, results.md
```

---

## Setup & Local Execution

For full cloud deployment, secret management, updates, and rollback procedures, see **[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)**.

### 1. Environment Variables
Copy `.env.example` → `.env` and `web/.env.example` → `web/.env.local` (or `web/.env`):
- **LiveKit:** `LIVEKIT_URL`, `NEXT_PUBLIC_LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET`, `LIVEKIT_AGENT_NAME=campus-agent`
- **AI Providers:** `DEEPGRAM_API_KEY`, `GROQ_API_KEY`, `GOOGLE_API_KEY`, `CLOUDFLARE_ACCOUNT_ID`, `CLOUDFLARE_API_TOKEN`
- **Database & Redis:** `DATABASE_URL` (direct Neon for local/agent/ingest; `-pooler` for Vercel), `UPSTASH_REDIS_REST_URL`, `UPSTASH_REDIS_REST_TOKEN`
- **Admin (`/admin`):** `ADMIN_PASSWORD_HASH`, `COOKIE_SECRET`

### 2. Migrate & Ingest Official Documents
```bash
cd voxcite
.venv/bin/python db/migrate.py
.venv/bin/python ingest/ingest.py
```

Ingest can run **fully locally** (`EMBEDDING_BACKEND=local`, same `bge-base-en-v1.5` weights via sentence-transformers — no Cloudflare quota needed, parity-verified cosine 1.00000 vs Cloudflare; ~2 GB install). See `docs/DEPLOYMENT.md` §4 and `docs/EVALS.md`.

### 3. Run Voice Worker & Web App
```bash
# Terminal 1: Python voice worker
cd voxcite/agent
../.venv/bin/python main.py download-files
../.venv/bin/python main.py dev

# Terminal 2: Next.js web app
cd voxcite/web
npm run dev
```

Open `http://localhost:3000/a/academic` for voice & text chat, `http://localhost:3000/admin` for the operator console, and `http://localhost:3000/about` for architecture and limits.

### 4. Run Tests & Evaluations
```bash
# Python unit + integration tests (132 tests)
cd voxcite && .venv/bin/pytest -v agent/tests ingest/tests

# Web unit tests (21 tests), lint, typecheck, and production build
cd voxcite/web && node --test src/lib/*.test.ts
cd voxcite/web && npm run lint && npm run build

# Voice pipeline end-to-end eval (11 scenarios)
cd voxcite && .venv/bin/python evals/voice_eval.py

# 70-question golden evaluation against running web server (see docs/EVALS.md)
cd voxcite && .venv/bin/python evals/run.py --base-url http://localhost:3000 --delay-seconds 4.5
```

---

## Scaling Architecture (10,000 Concurrent Calls)

To scale from this 4-session free-tier build to 10,000 concurrent calls (~55 new calls/second at 3-minute average duration):
- **Orchestrator fleet:** ~100 stateless worker nodes handling ~100 WebRTC sessions each behind a regional session router (`ap-south`, `us-east`, etc.) with warm pre-allocated processes.
- **Inference capacity:** Dedicated/self-hosted or contracted enterprise STT, LLM, and TTS pools co-located in the same region as the media SFU and orchestrators to eliminate cross-region RTT and free-tier RPM/TPM limits.
- **Event bus & storage:** Partitioned Kafka (`call_id` key) replacing single-stream Redis, decoupled DB/analytics/eval consumer groups, time- and tenant-sharded Postgres, and object storage (S3) for audio recordings if enabled.
- **Primary bottlenecks:** Model token throughput / provider concurrency first, followed by growing prompt context size as turns accumulate.
