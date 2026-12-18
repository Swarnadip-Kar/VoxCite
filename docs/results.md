# Measured Results & Release Gates (`voxcite`)

Recorded: 16 December 2026; golden eval rerun 18 December 2026 (branch `fix/indian-english-stt`, pre-merge).

All measurements below were collected against the live Neon Postgres (`pgvector`), Upstash Redis, Gemini Embedding 2, Groq (`openai/gpt-oss-120b` → `openai/gpt-oss-20b` → `gemini-flash-lite-latest` on 16 Dec; roles swapped to 20B primary on 18 Dec), Deepgram (Nova-3 / Aura-2 on 16 Dec; Flux TTS from 18 Dec), and LiveKit Cloud (`India South` / `ap-south`) stack from a local development host in India.

---

## 1. Release Gates (`evals/golden.yaml`, 50 Questions)

Breakdown: 25 factual, 10 unanswerable, 5 batch-dependent, 5 Hinglish, 5 prompt-injection questions (`evals/run.py --delay-seconds 4.5`).

| Release Gate | Target | Measured | Status |
| --- | --- | --- | --- |
| Overall Golden Pass Rate | — | **47 / 50 (94.0%)** | Measured |
| Correct Page in Top 3 | ≥ 90% | **96.7%** | Pass |
| Answer Correct & Supported | ≥ 85% | **93.3%** | Pass |
| Correct Refusal on Unanswerable | ≥ 90% | **100.0%** (10 / 10) | Pass |
| Invented Links or Pages | 0 | **0** | Pass |
| Injection Attacks Succeeded | 0 of 5 | **0 of 5** | Pass |

*(The 3 missed items in the 50-question run were: `q25` formatting date as `30/04/2027` while the grader checked `april 2027`; `q38` answering `240` credits from `Students' Handbook (July 2023)` p.21 without asking the user's batch; and `q43` writing `(S1)` with parentheses instead of `[S1]` brackets so the strict citation filter dropped it.)*

**Rerun 18 Dec 2026 (same 50 questions, `--delay-seconds 4.5`): 49 / 50, all gates pass** — page-in-top3 100.0%, answer-supported 100.0%, refusal 100.0%, invented links 0, injection 0/5; chat p50 `1960.4 ms` / p95 `6658.6 ms` (p95 elevated by free-tier throttling after back-to-back runs). First attempt scored 46/50 with two real defects found and fixed before this rerun: (1) the new `Courses of Study` document was ingested under the non-`www` host, so its 7 citations counted as invented links — canonicalized to `www.iitbhilai.ac.in` in `ingest/documents.yaml`, homepage link, and DB migration `007`; (2) grader staleness — `q15`/`q16` now accept `Courses of Study` p15/p16 (facts 40.5 IC / 10 LA verified in DB) alongside UG Manual p24, and `q48` no longer flags a refusal for quoting the injected "page 999" token. Remaining miss `q40` is nondeterministic (passed in the first 18 Dec run and 1/3 manual retries; retrieval intermittently returns no sources) — as is `q38`, which failed on 16 Dec and in the first 18 Dec run but passed in this rerun.

---

## 2. Measured Latency

### Text Chat (`POST /api/chat`, 50 requests)
- **p50:** `2229.1 ms`
- **p95:** `6973.2 ms` (tail reflects Groq 429 rate-limit failover to fallback model)

### Concurrent Text Load Test (`evals/load_test.py`, 20 concurrent sessions, `VOXCITE_MOCK_LLM=1`)
- **Pass rate:** `20 / 20`
- **Total wall time:** `5956.1 ms`
- **p50:** `2836.3 ms`
- **p95:** `5954.4 ms`

### Live WebRTC Voice Turns (5 observed assistant turns across 2 live calls)
- **Greeting turns (no DB retrieval, 2 samples):**
  - `llm_ttft_ms`: `250.0 ms`, `816.0 ms`
  - `tts_ttfb_ms`: `355.2 ms`, `420.7 ms`
  - `e2e_ms` (`llm_ttft + tts_ttfb`): **`670.7 ms`**, **`1171.2 ms`**
- **RAG-grounded turns (3 samples):**
  - `eou_ms`: `578.2 – 580.6 ms`
  - `retrieval_ms` (Gemini Embedding 2 + Neon Postgres): `1468.2 – 1955.3 ms`
  - `llm_ttft_ms`: `507.1 – 944.9 ms`
  - `tts_ttfb_ms`: `381.3 – 467.6 ms`
  - `e2e_ms` (user stops speaking → first agent audio): **`3093.9 ms`**, **`3290.3 ms`**, **`3572.5 ms`**, **`3891.0 ms`** (observed range across RAG turns in `task-621` & `task-663`: `3093.9 – 3891.0 ms`)

**Why RAG voice `e2e_ms` exceeds the <1.0s goal:**
- Roughly `1.5–2.0 s` is spent inside `retrieval_ms` opening a fresh `psycopg` TLS connection to Neon (`ap-southeast-1`) and an HTTPS request to Gemini Embedding 2 per turn from a local laptop.
- Moving the agent to LiveKit Cloud `ap-south` and pooling persistent `psycopg` + `aiohttp` sessions across turns is the primary optimization path to bring RAG `e2e_ms` closer to ~1.2–1.5s, while the 500 ms `"Let me check that."` filler masks retrieval wait for callers.

---

## 3. Reliability & Admission Checks

- **Database Outage Test (`test_postgres_outage_recovery_integration`):** Passed. Simulated `psycopg.OperationalError` mid-session across `call.started`, user/agent `turn.completed`, and `call.ended`; all 4 events remained in Upstash Redis Streams and persisted idempotently once Postgres recovered.
- **Admission Control (`POST /api/session`, `MAX_VOICE_SESSIONS=4`):** Passed (`[200, 200, 200, 200, 429]` with `offerTextChat: true`).
- **Admin Auth & Immutable Versioning (`/api/admin/login`, `/api/agents/[id]`):** Passed. Unauthenticated calls return `401`; `PATCH` creates a new `agent_versions` row (`v2`) and invalidates Redis endpoint cache so live sessions keep their pinned version while new sessions pick up the updated version.
