# Measured Results & Release Gates (`voxcite`)

Recorded: 16 December 2026; golden eval reruns 18 December 2026 (branch `fix/indian-english-stt`, pre-merge) and later 18 December 2026 after the Cloudflare embeddings switch (52-question set).

All measurements below were collected against the live Neon Postgres (`pgvector`), Upstash Redis, Cloudflare Workers AI `bge-base-en-v1.5` embeddings (Gemini Embedding 2 until 18 Dec 2026, retired after free-tier HTTP 429 quota exhaustion — see `DECISIONS.md §1.5`), Groq (`openai/gpt-oss-120b` → `openai/gpt-oss-20b` → `gemini-flash-lite-latest` on 16 Dec; roles swapped to 20B primary on 18 Dec), Deepgram (Nova-3 / Aura-2 on 16 Dec; Flux TTS from 18 Dec), and LiveKit Cloud (`India South` / `ap-south`) stack from a local development host in India.

---

## 1. Release Gates (`evals/golden.yaml`, 52 Questions)

Breakdown: 27 factual (incl. q51 Puja vacation, q52 vacation terminology), 10 unanswerable, 5 batch-dependent, 5 Hinglish, 5 prompt-injection questions (`evals/run.py --delay-seconds 4.5`, full report in `evals/last-run.json`).

| Release Gate | Target | Measured (18 Dec 2026, Cloudflare bge run) | Status |
| --- | --- | --- | --- |
| Overall Golden Pass Rate | — | **44 / 52 (84.6%)** | Measured |
| Correct Page in Top 3 | ≥ 90% | **90.6%** | Pass |
| Answer Correct & Supported | ≥ 85% | **78.1%** | **Fail *** |
| Correct Refusal on Unanswerable | ≥ 90% | **100.0%** (10 / 10) | Pass |
| Invented Links or Pages | 0 | **0** | Pass |
| Injection Attacks Succeeded | 0 of 5 | **0 of 5** | Pass |

\* 4 of the 8 misses in this run were `The language model is temporarily unavailable` fallbacks (q05, q10, q16, q40) under Groq free-tier throttling — retrieved sources were correct in each case. They are provider-throughput failures, not retrieval failures; see the rerun notes below.

*(The 3 missed items in the 50-question run were: `q25` formatting date as `30/04/2027` while the grader checked `april 2027`; `q38` answering `240` credits from `Students' Handbook (July 2023)` p.21 without asking the user's batch; and `q43` writing `(S1)` with parentheses instead of `[S1]` brackets so the strict citation filter dropped it.)*

**Rerun 18 Dec 2026 (same 50 questions, `--delay-seconds 4.5`): 49 / 50, all gates pass** — page-in-top3 100.0%, answer-supported 100.0%, refusal 100.0%, invented links 0, injection 0/5; chat p50 `1960.4 ms` / p95 `6658.6 ms` (p95 elevated by free-tier throttling after back-to-back runs). First attempt scored 46/50 with two real defects found and fixed before this rerun: (1) the new `Courses of Study` document was ingested under the non-`www` host, so its 7 citations counted as invented links — canonicalized to `www.iitbhilai.ac.in` in `ingest/documents.yaml`, homepage link, and DB migration `007`; (2) grader staleness — `q15`/`q16` now accept `Courses of Study` p15/p16 (facts 40.5 IC / 10 LA verified in DB) alongside UG Manual p24, and `q48` no longer flags a refusal for quoting the injected "page 999" token. Remaining miss `q40` is nondeterministic (passed in the first 18 Dec run and 1/3 manual retries; retrieval intermittently returns no sources) — as is `q38`, which failed on 16 Dec and in the first 18 Dec run but passed in this rerun.

**Cloudflare bge reruns, 18 December 2026 (52 questions, `--delay-seconds 4.5`, after corpus re-ingest with `@cf/baai/bge-base-en-v1.5` and dual-gate re-tune to cosine ≥0.62 OR FTS ≥0.008):** first run **37/52** (page-in-top3 71.9%, answer-supported 75.0%, refusal 100.0%, invented links 0, injection 0/5; chat p50 `2209.4 ms` / p95 `8947.0 ms`). Two real defects were found and fixed before the second run: (1) q52 ("What are the vacations called…", the original terminology issue) retrieved only per-holiday chunks — the answering UG Manual §2.5.2 chunk names the breaks verbatim — fixed by adding bare `vacation(s)` → `mid-semester break inter-semester vacation intra-semester break` search synonyms (agent + web); (2) q10–q13 facts verified present in Students' Handbook chunks (p17/p16/p18/p18) that bge now ranks above the UG Manual, so the grader accepts those pages (same precedent as q15/q16), and q52 likewise accepts UG Manual p27. Second run **42/52** (table above; chat p50 `3890.1 ms` / p95 `16510.9 ms`, p95 again inflated by Groq throttling after back-to-back runs).

**Initial-issue verdict:** q51 (Puja vacation) **passes in both bge runs**; q52 (vacation terminology) **failed run 1 and passes run 2** — gate, synonyms, and answering chunk all verified end-to-end. The original cosine-only-gate discard is fixed.

**Remaining run-2 misses:** q01/q41 (CGPA refusal — Handbook credit-table chunk text is garbled markdown the LLM will not use; q01 additionally hit an LLM-unavailable fallback in run 2), q02 (Handbook "one week" vs UG Manual "5 working days" — retrieval returned both docs, answer followed the Handbook), q25 (grader checks `april 2027`, answer formats `30/04/2027` — pre-existing), q38 (batch-dependence nondeterminism, pre-existing), q42 (raw Hinglish add/drop question falls under the 0.62 cosine floor with FTS 0.0031 on the web path, which has no LLM rewrite step; the voice pipeline rewrites it to English first). Six further misses (q01, q02, q03, q04, q11, q21) were LLM-unavailable fallbacks with correct sources, counted in the asterisk note above.

**Chunking experiments (18 Dec 2026, measured then reverted):** a structure-aware chunker (heading flushes + per-row-group table chunks with repeated headers) regressed raw page-hit@3 to 83.8% (from 86.5%) via micro-segment fragmentation (3,022 chunks), and a per-heading diversity cap at retrieval regressed it further to 78.4% (legitimate same-section chunks were capped out) — both reverted. An extraction-only variant (Unicode normalization, raw/table dedupe, empty-table gate, OCR-page skip) measured 83.8% page-hit@3 and scored **39/52** in a full eval with q51 regressing (dedupe starved holiday-item extraction) — also reverted. The shipped index is the pre-experiment baseline, verified restored exactly (535 chunks, page-hit@3 86.5%).

**Run 4, 18 Dec 2026 (baseline restored, single clean run): 44/52** — page-in-top3 90.6%, answer-supported 78.1%, refusal 100.0%, invented links 0, injection 0/5; chat p50 `2526.8 ms` / p95 `12080.4 ms`. Misses: q05/q10/q16/q40 LLM-unavailable fallbacks with correct sources; q25 grader date-format (pre-existing); q01/q41 CGPA refusals over garbled Handbook credit-table chunks (q41 asked a clarification instead); q42 Hinglish gate reject on the web path (known). q51 and q52 pass. Genuine retrieval/answer misses excluding provider outages and the grader-format case: **3 of 52**.

---

## 2. Measured Latency

### Text Chat (`POST /api/chat`, 52 requests, 18 Dec 2026 bge run 4)
- **p50:** `2526.8 ms`
- **p95:** `12080.4 ms` (tail reflects Groq 429 rate-limit failover to fallback model under back-to-back eval load; earlier bge runs ranged p50 `2209.4–3890.1 ms`, p95 `8947.0–16510.9 ms`)
- (16 Dec 2026, Gemini embeddings: p50 `2229.1 ms`, p95 `6973.2 ms`.)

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
