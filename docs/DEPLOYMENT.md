# VoxCite Deployment, Configuration & Operations Guide

Complete step-by-step guide to deploying, updating, and operating every component of **VoxCite** across **Neon Postgres (`pgvector`)**, **Upstash Redis**, **Cloudflare Workers AI**, **Deepgram**, **Groq**, **Google Gemini**, **LiveKit Cloud (`/agent`)**, and **Vercel (`/web`)**.

---

## 1. Architecture & Provider Topology

| Component | Host / Service | Purpose | Free-Tier Notes |
| --- | --- | --- | --- |
| **Web App (`/web`)** | Vercel (`sin1` / Singapore) | Next.js App Router UI (`/`, `/a/[slug]`, `/admin`, `/about`) + SSE `/api/chat` + `/api/session` + `/api/help` | Serverless; use Neon **pooled** `DATABASE_URL` |
| **Voice Worker (`/agent`)** | LiveKit Cloud (`ap-south` / Mumbai) | Python LiveKit Agents worker (`campus-agent`), VAD, TurnDetector, STT/TTS, RAG retrieval, in-process Redis Streams DB consumer | 1,000 agent-min/mo, 5 concurrent sessions (capped at 4); use Neon **direct** `DATABASE_URL` |
| **Database (`/db`)** | Neon Postgres + `pgvector` (`ap-southeast-1`) | Documents, `vector(768)` + `tsvector` chunks (`search_chunks` RRF), versioned agent configs, calls, turns, help requests | 1 GB storage, 100 CU-hours/mo, suspends after 5 idle min |
| **Cache & Streams** | Upstash Redis (REST) | Active voice slot admission (`vox:active_sessions`), rate limiting, `vox:agent_cfg:<slug>` cache, `call-events` Redis Stream + DLQ | 500k commands/mo, 250 MB |
| **Embeddings** | Cloudflare Workers AI | `@cf/baai/bge-base-en-v1.5` (`768`-dim, `pooling: "cls"`) | 10,000 neurons/day free; degrades cleanly to Postgres FTS on HTTP 429 |
| **STT & TTS** | Deepgram | Nova-3 multilingual (`multi`, `en-IN`/`hi` hints + domain keyterms) & Flux TTS (`flux-rohan-en` + regional voices) | $200 one-time PAYG credit |
| **LLM Chain** | Groq + Google Gemini | `openai/gpt-oss-20b` → `openai/gpt-oss-120b` → `gemini-flash-lite-latest` fallback | Free tier handles 429 failover automatically |

---

## 2. Prerequisites & Local Tooling

```bash
# 1. Node.js 20+ and Python 3.11+ (local venv uses Python 3.13; LiveKit Cloud Dockerfile uses 3.11.11)
node --version
python3 --version

# 2. LiveKit CLI (for deploying/updating the Python voice agent)
brew install livekit-cli
lk cloud auth
```

Set up Python environment (from `voxcite/`):

```bash
cd voxcite
python3 -m venv .venv
.venv/bin/pip install -r agent/requirements.txt truststore pyyaml beautifulsoup4 pdfplumber requests tokenizers
# Optional symlink if using agent/.venv:
# ln -s ../.venv agent/.venv
```

---

## 3. Database Setup & Migrations (`/db`)

1. Create a **Neon Postgres** project in `ap-southeast-1` (Singapore) so it is close to both Vercel `sin1` and LiveKit `ap-south`.
2. Copy **two** connection strings from the Neon Console:
   - **Direct endpoint** (no `-pooler` in hostname): used for `db/migrate.py`, `ingest/ingest.py`, local dev, and the Python `/agent` worker.
   - **Pooled endpoint** (hostname contains `-pooler`): used **only** for Vercel serverless functions (`/web`).
3. Apply all schema migrations (`001`–`014`; 012 adds the course catalogue, 013–014 the exact-match/marker-first prompt rules), the hybrid `search_chunks()` SQL function (`db/search.sql`), and default agent seed (`db/seed.sql`):

```bash
cd voxcite
# Ensure .env has direct DATABASE_URL
.venv/bin/python db/migrate.py
```

All migrations in `db/migrations/` are idempotent and safe to re-run whenever new migrations are added.

---

## 4. Document Ingestion (`/ingest`)

1. Ensure `voxcite/.env` has:
   - `DATABASE_URL` (direct Neon connection string)
   - `CLOUDFLARE_ACCOUNT_ID` and `CLOUDFLARE_API_TOKEN` (Workers AI Read + Edit permissions; free Workers plan is sufficient)
   - `EMBEDDING_MODEL=@cf/baai/bge-base-en-v1.5`
   - `EMBEDDING_DIM=768`
2. Configure sources in `ingest/documents.yaml`.
3. Dry-run extraction and chunking (no DB/embedding calls):

```bash
cd voxcite
.venv/bin/python ingest/ingest.py --dry-run
```

4. Ingest into Neon Postgres:

```bash
# Normal incremental ingest (skips documents whose SHA-256 hash is unchanged)
.venv/bin/python ingest/ingest.py

# Force re-embed & re-insert all documents (needed after chunker or embedding model changes)
.venv/bin/python ingest/ingest.py --force

# Force re-ingest specific documents only (saves Cloudflare daily neurons)
.venv/bin/python ingest/ingest.py --force --only "UG Manual" --only "Academic Calendar 2026-27 Monsoon"
```

> **Important:** `ingest/embeddings.py` and both runtime retrievers (`agent/retrieval.py` and `web/src/lib/retrieval.ts`) MUST use the exact same embedding model (`@cf/baai/bge-base-en-v1.5`) and pooling (`cls`). Never mix `cls` and `mean` pooling spaces.

**Local embedding backend (quota bypass for ingest):** set `EMBEDDING_BACKEND=local` to run the identical `BAAI/bge-base-en-v1.5` weights on the ingest machine via sentence-transformers (CLS pooling, matching Cloudflare `pooling="cls"`; ~2 GB install incl. torch + ~440 MB model cache). Vectors land in the same 768-dim space, so switching back to Cloudflare needs no re-ingest — parity verified 19 Dec 2026: local vs Cloudflare-backup cosine **1.00000** on 5 test texts. Runtime query embedding in `/agent` and `/web` still uses Cloudflare (backup-account fallback on 429, then FTS). Note: chunk budgeting also needs the `tokenizers` package (true BGE token counts; see `ingest/chunker.py`).

---

## 5. Deploying the Voice Agent to LiveKit Cloud (`/agent`)

### Initial Creation (`lk agent create`)

1. Build an external secrets file **outside** the Git repository (never commit secrets):

```bash
cd voxcite/agent
cp ../.env ~/voxcite-agent-secrets.env
# Ensure ~/voxcite-agent-secrets.env contains:
#   DEEPGRAM_API_KEY, GROQ_API_KEY, GOOGLE_API_KEY,
#   CLOUDFLARE_ACCOUNT_ID, CLOUDFLARE_API_TOKEN,
#   EMBEDDING_MODEL=@cf/baai/bge-base-en-v1.5, EMBEDDING_DIM=768,
#   MIN_COSINE_SIMILARITY=0.62, MIN_FTS_RANK_FALLBACK=0.008,
#   LLM_PRIMARY=openai/gpt-oss-20b, LLM_FALLBACK=openai/gpt-oss-120b,
#   LLM_GEMINI_FALLBACK=gemini-flash-lite-latest, LLM_REASONING_EFFORT=low,
#   DATABASE_URL (DIRECT Neon URL), UPSTASH_REDIS_REST_URL, UPSTASH_REDIS_REST_TOKEN
#   Optional: CLOUDFLARE_ACCOUNT_ID_BACKUP / CLOUDFLARE_API_TOKEN_BACKUP
#   (query-embedding fallback account, tried once on primary HTTP 429)
```

2. Create and deploy the agent in `ap-south` (Mumbai):

```bash
cd voxcite/agent
lk agent create --region ap-south --secrets-file ~/voxcite-agent-secrets.env --yes
```

This writes `voxcite/agent/livekit.toml` (which holds only the LiveKit project subdomain and agent ID — no secrets — and is committed to Git).

3. Verify worker health and logs:

```bash
lk agent status
lk agent logs
```

> **Tip:** Stop any local `python main.py dev` worker before testing deployed calls; otherwise two workers register under `campus-agent` and compete for dispatched rooms.

### Updating the Deployed Voice Agent

- **Code / dependency updates (`agent/`):**
  `agent/Dockerfile` pre-downloads Silero VAD and turn-detector fallback weights at build time and installs `agent/requirements.txt`. After committing/testing code locally:
  ```bash
  cd voxcite/agent
  lk agent deploy --yes
  lk agent status
  ```
- **Secrets / API key updates (without changing code, or before deploy):**
  ```bash
  cd voxcite/agent
  lk agent update-secrets --secrets-file ~/voxcite-agent-secrets.env
  lk agent deploy --yes
  ```
- **Rollback if a deploy misbehaves:**
  ```bash
  cd voxcite/agent
  lk agent versions
  lk agent rollback
  ```

---

## 6. Deploying the Web App to Vercel (`/web`)

1. Go to [vercel.com](https://vercel.com) → **Add New → Project** → import `Swarnadip-Kar/VoxCite`.
2. Set **Root Directory** to `web` (Next.js preset auto-detected).
3. In **Project Settings → Functions**, set the region to **`sin1` (Singapore)** so serverless `/api/chat` and `/api/session` sit next to Neon `ap-southeast-1`.
4. Generate admin credentials locally:
   ```bash
   # Password hash (SHA-256 hex, or salted scrypt:<saltHex>:<hashHex>)
   printf '%s' 'your-strong-admin-password' | shasum -a 256 | awk '{print $1}'

   # Cookie signing secret (>= 16 chars)
   openssl rand -hex 32
   ```
5. Add **Environment Variables** (Production & Preview) matching `web/.env.example`:
   - `LIVEKIT_URL`, `NEXT_PUBLIC_LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET`, `LIVEKIT_AGENT_NAME=campus-agent`
   - `GROQ_API_KEY`, `GOOGLE_API_KEY`, `LLM_PRIMARY=openai/gpt-oss-20b`, `LLM_FALLBACK=openai/gpt-oss-120b`, `LLM_GEMINI_FALLBACK=gemini-flash-lite-latest`, `LLM_REASONING_EFFORT=low`
   - `CLOUDFLARE_ACCOUNT_ID`, `CLOUDFLARE_API_TOKEN`, optional `CLOUDFLARE_ACCOUNT_ID_BACKUP`/`CLOUDFLARE_API_TOKEN_BACKUP` (fallback on primary HTTP 429), `EMBEDDING_MODEL=@cf/baai/bge-base-en-v1.5`, `EMBEDDING_DIM=768`, `RETRIEVAL_TOP_K=3`, `RETRIEVAL_CANDIDATE_K=20`, `MIN_COSINE_SIMILARITY=0.62`, `MIN_FTS_RANK_FALLBACK=0.008`
   - `DATABASE_URL` (**POOLED** Neon connection string containing `-pooler`)
   - `UPSTASH_REDIS_REST_URL`, `UPSTASH_REDIS_REST_TOKEN`
   - `MAX_VOICE_SESSIONS=4`
   - `ADMIN_PASSWORD_HASH`, `COOKIE_SECRET`
6. Deploy; subsequent pushes to `main` redeploy `/web` automatically via Vercel Git integration.

---

## 7. Updating & Maintaining Each Part in Production

| What Changed | Exact Steps to Update Safely |
| --- | --- |
| **Web UI / `/api/*` routes (`web/`)** | Run tests + `npm run lint && npm run build`, then `git push` (Vercel auto-deploys). |
| **Voice agent code (`agent/`)** | Run `pytest`, then `cd voxcite/agent && lk agent deploy --yes && lk agent status`. |
| **Database schema / prompt migrations (`db/`)** | Add an idempotent `db/migrations/0XX_*.sql` file, run `.venv/bin/python db/migrate.py`, and invalidate the Redis config cache (`DEL vox:agent_cfg:academic` or save in `/admin`) so new sessions pick up changes immediately instead of waiting 300s for TTL expiry. |
| **Prompt / model config via UI** | Log in to `/admin` and update the active agent version — this inserts an immutable `agent_versions` row (`v2`, `v3`, ...) and deletes `vox:agent_cfg:academic`. Live calls keep their pinned version; new calls use the new version. |
| **Official PDFs / calendars (`ingest/`)** | Update `ingest/documents.yaml` if URLs/years change, run `.venv/bin/python ingest/ingest.py` (or `--force --only "<title>"` if chunker logic changed). No app redeploy is required once Neon chunks update. |
| **30-day transcript purge** | Open `/admin` and click **Purge >30d** (`POST /api/admin/retention`). Deletes `calls` and cascades `call_turns` older than 30 days while preserving `help_requests` (`on delete set null`). |
| **API keys / DB credentials** | Update Vercel Env Vars (+ redeploy `/web`), update `~/voxcite-agent-secrets.env` + `lk agent update-secrets` + `lk agent deploy --yes`, and update local `.env`. |

---

## 8. Pre-Release Verification Checklist

Run these checks locally before shipping changes:

```bash
# 1. Python unit tests (agent + ingest)
cd voxcite
.venv/bin/pytest agent/tests ingest/tests -v

# 2. Web unit tests, lint, and production build
cd voxcite/web
node --experimental-strip-types --test src/lib/auth.test.ts src/lib/citations.test.ts src/lib/retrieval.test.ts
npm run lint && npm run build

# 3. Voice pipeline E2E eval (live DB + LLM fallback chain)
cd voxcite
.venv/bin/python evals/voice_eval.py

# 4. Golden 57-question release-gate eval against local production server
cd voxcite/web && npx next start -p 3000 &
cd voxcite && .venv/bin/python evals/run.py --base-url http://localhost:3000 --delay-seconds 4.5 --json-out evals/last-run.json
```

### Live Production Smoke Test (Mobile Data)
1. Open `https://<your-vercel-domain>/a/academic` on mobile data (outside local Wi-Fi).
2. Start a voice call (allow 10–20s on first wake if LiveKit scaled the worker to zero).
3. Ask a leave-policy question, a Puja-holiday or 2026-holiday-list question, and interrupt the agent mid-sentence to verify barge-in and on-screen source cards.
4. Test the Text Chat tab and confirm clickable `#page=` citations render.
5. Sign in to `/admin` and confirm the call transcript, citations, and latency breakdown (`eou_ms`, `retrieval_ms`, `llm_ttft_ms`, `tts_ttfb_ms`, `e2e_ms`) persisted via Redis Streams → Neon Postgres.

---

## 9. Troubleshooting Free-Tier Limits

- **Cloudflare HTTP 429 (`used up your daily free allocation of 10,000 neurons`):**
  - Resets daily at `00:00 UTC`. During exhaustion, `embed_query_async` / `embedQuery` automatically returns `None` and both `/agent` and `/web` degrade gracefully to Postgres FTS search. Avoid unnecessary full `--force` re-ingests when only one document changed; use `--only "<Title>"`. Ingest can bypass the quota entirely with `EMBEDDING_BACKEND=local` (§4, parity-verified cosine 1.00000 vs Cloudflare), and runtime queries can fall back to a backup account via `CLOUDFLARE_ACCOUNT_ID_BACKUP`/`CLOUDFLARE_API_TOKEN_BACKUP` (retried once on 429). Evals run during exhaustion measure FTS-only mode — label them as such (see docs/EVALS.md §7).
- **Groq HTTP 429 (100 RPD / TPM cap):**
  - Both `/agent` (`FallbackAdapter`) and `/web` (`streamGroqAnswer`) automatically fail over `openai/gpt-oss-20b` → `openai/gpt-oss-120b` → `gemini-flash-lite-latest`. Note that the Gemini fallback in `/web` uses `generateContent` (non-streaming), which increases perceived TTFT during failover.
- **Neon cold start (~5 min idle suspend):**
  - First DB query after idle takes ~1–2s extra; `/api/health` intentionally avoids touching Neon so idle compute stays within the 100 CU-hour/mo allowance.
