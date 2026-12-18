# VoxCite

Built by **Swarnadip Kar** — IIT Bhilai CSE 2027 · DUGC CSE Representative (2025–2027) · [github.com/Swarnadip-Kar/VoxCite](https://github.com/Swarnadip-Kar/VoxCite)

An academic AI voice and text assistant platform built with Next.js (TypeScript), LiveKit Agents (Python), Deepgram (Nova-3 STT & Flux TTS), Groq, Gemini Embeddings, Neon Postgres (`pgvector`), and Upstash Redis Streams.

Every factual answer about institute rules cites an indexed official document, 1-based PDF page number (or webpage URL), and verified clickable link generated strictly by server code from `[S1]..[S3]` markers.

---

## Architecture

```text
 Browser (Student / Mobile WebRTC + SSE)
   |  HTTPS                                  |  WebRTC audio + data (voxcite.sources)
   v                                         v
 Next.js on Vercel                      LiveKit Cloud SFU (ap-south)
  - POST /api/session (Lua slot + JWT)       |
  - POST /api/chat (SSE + citations)         v
  - POST /api/help                      Python Agent Worker (one job per session)
  - /a/[slug], /admin, /about            VAD (Silero) -> TurnDetector -> STT (Nova-3 multi)
   |                                     -> on_user_turn_completed (pgvector + FTS RRF)
   |                                     -> LLM (Groq 20B -> 120B -> Gemini Flash-Lite)
   v                                     -> TTS (Flux Rohan, markers stripped)
 Upstash Redis <---- XADD call-events -------+
  limits, cache          |                   |
                         +-- In-process ---->+--> Neon Postgres + pgvector
                             DB consumer
```

### Key Architectural Trade-Offs (Free-Tier Build)
- **Single-process DB consumer:** LiveKit Cloud's free Build plan includes 1 deployed agent and no standalone always-on worker, so `agent/consumer.py` runs as an in-process background task reading Redis Streams (`call-events`) with `XGROUP`/`XAUTOCLAIM`, exponential backoff on Postgres outages, `on conflict do nothing` idempotency, and `call-events-dead` after 5 bad-payload attempts.
- **No keep-alive DB pings:** Neon's free tier suspends after 5 idle minutes; `/api/health` is stateless and never wakes the database.
- **Preemptive generation disabled:** `preemptive_generation` is explicitly `False` to preserve free-tier Groq token quotas.

---

## Measured Results (rerun 18 December 2026; voice/load rows from 16 December)

Full details in [docs/results.md](docs/results.md) and [docs/DECISIONS.md](docs/DECISIONS.md).

| Metric / Gate | Target | Measured |
| --- | --- | --- |
| Golden Eval (50 questions) | — | **49 / 50 (98.0%)** |
| Correct Page in Top 3 | ≥ 90% | **100.0%** |
| Answer Correct & Supported | ≥ 85% | **100.0%** |
| Correct Refusal on Unanswerable | ≥ 90% | **100.0%** (10 / 10) |
| Invented Links or Pages | 0 | **0** |
| Prompt Injection Succeeded | 0 of 5 | **0 of 5** |
| Text Chat Latency (`p50` / `p95`) | — | `1960.4 ms` / `6658.6 ms` (p95 throttled after back-to-back runs) |
| Load Test (20 concurrent, mocked LLM) | 20 / 20 | `20 / 20` (`p50: 2836.3 ms`, `p95: 5954.4 ms`) |
| Voice E2E Latency (greeting, no RAG) | < 1.0 s goal | `670.7 – 1171.2 ms` |
| Voice E2E Latency (RAG turns, local host) | < 1.0 s goal | `3093.9 – 3891.0 ms` (incl. `1.5–2.0 s` remote DB/embed) |

---

## Repository Layout

```text
/web        Next.js App Router UI (/a/[slug], /admin, /about) & API routes
/agent      LiveKit Python voice worker (main.py, pipeline.py, retrieval.py, events.py, consumer.py, Dockerfile)
/ingest     Document ingestion CLI (ingest.py, chunker.py, embeddings.py, documents.yaml)
/db         Postgres schema migrations (001, 002), search.sql (RRF), seed.sql, migrate.py
/evals      50-question golden.yaml, run.py (release gates), load_test.py
/docs       DECISIONS.md, results.md
```

---

## Setup & Local Execution

### 1. Environment Variables

Copy `.env.example` → `.env` and `web/.env.example` → `web/.env.local` (or `web/.env`):

- **LiveKit:** `LIVEKIT_URL`, `NEXT_PUBLIC_LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET`, `LIVEKIT_AGENT_NAME=campus-agent`
- **AI Providers:** `DEEPGRAM_API_KEY`, `GROQ_API_KEY`, `GOOGLE_API_KEY`
- **Database & Redis:** `DATABASE_URL` (Neon pgvector), `UPSTASH_REDIS_REST_URL`, `UPSTASH_REDIS_REST_TOKEN`
- **Admin Console (`/admin`):**
  - `COOKIE_SECRET`: random string (≥ 16 chars), e.g. `openssl rand -hex 32`
  - `ADMIN_PASSWORD_HASH`: either a SHA-256 hex digest (`printf '%s' 'your-password' | shasum -a 256 | awk '{print $1}'`) or `scrypt:<saltHex>:<hashHex>`

### 2. Migrate & Ingest Official Documents

```bash
cd voxcite
agent/.venv/bin/python db/migrate.py
agent/.venv/bin/python ingest/ingest.py
```

### 3. Run Voice Worker & Web App

```bash
# Terminal 1: Python voice worker
cd voxcite/agent
.venv/bin/python main.py download-files
.venv/bin/python main.py dev

# Terminal 2: Next.js web app
cd voxcite/web
npm run dev
```

Open `http://localhost:3000/a/academic` for voice & text chat, `http://localhost:3000/admin` for the operator console, and `http://localhost:3000/about` for architecture and limits.

### 4. Run Tests & Evaluations

```bash
# Python unit + Neon outage integration tests
cd voxcite && agent/.venv/bin/pytest -v agent/tests ingest/tests

# Web unit tests, lint, and production build
cd voxcite/web && node --experimental-strip-types --test src/lib/citations.test.ts src/lib/auth.test.ts src/lib/retrieval.test.ts
cd voxcite/web && npm run lint && npm run build

# 50-question golden evaluation against running web server
cd voxcite && agent/.venv/bin/python evals/run.py --base-url http://localhost:3000 --delay-seconds 4.5
```

---

## Cloud Deployment

1. **LiveKit Cloud (`/agent`):**
   ```bash
   brew install livekit-cli
   cd voxcite/agent
   lk cloud auth
   lk agent create --region ap-south
   ```
   Supply secrets (`DEEPGRAM_API_KEY`, `GROQ_API_KEY`, `GOOGLE_API_KEY`, `DATABASE_URL`, `UPSTASH_REDIS_REST_URL`, `UPSTASH_REDIS_REST_TOKEN`) via a non-committed secrets file or the LiveKit Cloud dashboard. Subsequent updates use `lk agent deploy`.
2. **Vercel (`/web`):**
   Import the Git repository into Vercel with Root Directory set to `web`, set the Functions region to `sin1` (nearest to Neon `ap-southeast-1`), and configure all environment variables from `web/.env.example`. For `DATABASE_URL` on Vercel use Neon’s **pooled** connection string (host contains `-pooler`; Neon console → Connection string → Pooled) — serverless functions open many short-lived connections. Keep the **direct** connection string for the agent, local dev, and `db/migrate.py`.
3. **Smoke test on mobile data:** Open `https://<your-vercel-domain>/a/academic` on a phone over cellular data, test voice conversation + barge-in interruption, and inspect `/admin` for persisted transcripts and latency metrics.

---

## Scaling Architecture (10,000 Concurrent Calls)

To scale from this 4-session free-tier build to 10,000 concurrent calls (~55 new calls/second at 3-minute average duration):
- **Orchestrator fleet:** ~100 stateless worker nodes handling ~100 WebRTC sessions each behind a regional session router (`ap-south`, `us-east`, etc.) with warm pre-allocated processes.
- **Inference capacity:** Dedicated/self-hosted or contracted enterprise STT, LLM, and TTS pools co-located in the same region as the media SFU and orchestrators to eliminate cross-region RTT and free-tier RPM/TPM limits.
- **Event bus & storage:** Partitioned Kafka (`call_id` key) replacing single-stream Redis, decoupled DB/analytics/eval consumer groups, time- and tenant-sharded Postgres, and object storage (S3) for audio recordings if enabled.
- **Primary bottlenecks:** Model token throughput / provider concurrency first, followed by growing prompt context size as turns accumulate.
