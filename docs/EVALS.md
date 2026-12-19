# Evaluation & Test Map (`voxcite`)

Single inventory of every test/eval suite in this repo, how to run it, and the
latest measured results. Landed 19 Dec 2026 alongside the chunking/STT/course-
catalogue/provenance work (migrations 012–014). Historical run-by-run detail
for the 52q/57q era stays in [results.md](results.md); this file is the current
baseline.

---

## 1. Suite inventory

| Suite | Path | Command | Latest result (19 Dec 2026) |
| --- | --- | --- | --- |
| Python unit/integration | `agent/tests/`, `ingest/tests/` | `.venv/bin/python -m pytest agent/tests ingest/tests -q` | **132 passed** |
| Web unit (`node:test`) | `web/src/lib/*.test.ts` | `cd web && node --test src/lib/*.test.ts` | **21 passed** |
| Typecheck + lint + build | `web/` | `npx tsc --noEmit && npm run lint && npm run build` | all clean |
| Golden text eval (70q) | `evals/golden.yaml`, `evals/run.py` | see §3 | **63/70 passed** (`evals/last-run.json`) |
| Voice-pipeline eval (12 scenarios) | `evals/voice_eval.py` | see §4 | **9/11 passed** (last full run; +1 regression scenario since) |
| Load test (mocked LLM, 20 concurrent) | `evals/load_test.py` | `.venv/bin/python evals/load_test.py` | 20/20 (18 Dec measurement) |
| Offline chunk-token audit | ad-hoc script (§5) | tokenizer over live `chunks.content` | **max 450 tokens, 0/902 > 510** |
| Offline recall@k audit | ad-hoc script (§5) | local embeddings + `search_chunks` | recall@3 85.5% → @5 90.9% (see §6) |
| Local↔Cloudflare parity check | ad-hoc script (§5) | embed same texts both ways | **cosine 1.00000** (5 texts) |

Corpus/index state at measurement time: **902 active chunks** across 6
documents (UG Manual 107, Handbook 125, Calendar Monsoon 6, Calendar
Winter&Summer 6, CCPS 2, Courses of Study 656) plus **388 structured course
rows** in `courses` (migration 012). All chunks were (re)embedded with the
local BGE backend — vector-space parity with Cloudflare verified in §5.

---

## 2. Python unit tests (132)

- `agent/tests/test_pipeline.py` — config/env, turn handling, STT repair,
  rewrite-token guard, source-question handling, follow-up retry, reply
  language mirroring, greeting scope.
- `agent/tests/test_courses.py` — course catalogue matching (code/title/
  ambiguity), fail-soft lookup, fragment-joined follow-up context, recorded
  citation provenance (`record_cited_sources`, unsupported numbers),
  catalogue citations attached by quoted course code when the LLM omits
  markers (live-transcript regression), catalogue source injection,
  weak-result rewrite path.
- `agent/tests/test_stt_confusions.py` — STT confusion repairs
  (leaf→leave, UGBTEC→UG BTech, CSC→CSE, credit score(s)→credits) and the
  bare-`score` synonym rule.
- `agent/tests/test_m3_m4.py` — citation marker parsing, event/citation
  payloads, refusal handling.
- `agent/tests/test_retrieval_gate.py` — dual-gate floors, Cloudflare
  embedding + backup-account (HTTP 429) retry, FTS degradation.
- `agent/tests/test_greeting.py` — scripted greeting scope.
- `agent/tests/conftest.py` — stubs the live course-catalogue lookup so
  pipeline tests never touch a DB (tests that exercise injection override it).
- `ingest/tests/test_ingest.py` — PDF/HTML extraction, table markdown,
  per-course chunk splitting (incl. prerequisite/overlap false-positives and
  continuation carry-over), catalogue extraction, BGE-token budget cap,
  table-header repetition, Cloudflare + local embedding backends.

## 3. Golden text eval (70 questions)

`evals/golden.yaml`: 38 factual (incl. 14 Courses of Study — the original 57q
set had **zero** CoS questions, which is how the CSL202 near-match shipped),
10 unanswerable, 5 batch-dependent, 5 Hinglish, 5 prompt-injection, plus
terminology/calendar additions. `evals/run.py` grades facts (all/any),
page-in-top-3, refusals, invented links (URL prefix allowlist), and injection
leaks; Unicode hyphens are normalized before fact checks.

```bash
# Full gate against a local server (hybrid retrieval via backup CF account):
cd web && CLOUDFLARE_ACCOUNT_ID_BACKUP=… # see §7
.venv/bin/python /tmp/run_web.py 3 &     # or: next start with env overrides
cd .. && .venv/bin/python evals/run.py --base-url http://localhost:3100 \
  --delay-seconds 3 --json-out evals/last-run.json

# Subsets: --ids q58,q63,q68   /   --limit N
```

**Latest full run (19 Dec 2026, local server, backup-account embeddings,
top_k=3, on the 450-token index with marker-first prompt): 63/70 passed** —
page-in-top3 **88.0%**, answer-supported **94.0%**, unanswerable refusal
**100% (10/10)**, invented links **0**, injection **0/5**, chat p50
`1865.3 ms` / p95 `2643.3 ms`. Failures: q03, q10, q16, q17, q23, q41, q45
(single-run snapshot; LLM nondeterminism moves individual questions between
runs). Split by set: original 57 questions 50/57 passed (page-in-top3
83.3%), new 13 questions **13/13**, Courses of Study **12/12** with
page-in-top3 100%. Full detail: `evals/last-run.json`. (Previous same-day
run at the 350-token cap, pre-marker-fix: 59/70, 86.0% / 82.0%.)

Historical baseline (superseded, no CoS coverage): 50/57 passed, page-in-top3
94.6%, answer-supported 86.5% — see [results.md](results.md). Do not compare
across sets/modes (FTS-only vs hybrid) without noting the difference.

Courses of Study subset (q58–q61, q63–q70) measured 2026-12-19: page-in-top3
100% in both the prod run (FTS+catalogue mode during quota exhaustion) and
the local hybrid runs.

## 4. Voice-pipeline eval (12 scenarios)

`evals/voice_eval.py` drives `CampusVoiceAgent.on_user_turn_completed`
in-process against live Neon + Groq, including multi-turn split/transcript
scenarios. Run with backup-account env overrides (shell env wins over
`.env`, which the script loads with `override=False`).

**Latest full run (19 Dec 2026, on the 450-token index): 9/11 passed.**
Since then one regression scenario was added (`title_bracket_awards`:
model must not emit `[UG Manual]`-style title brackets; sources must be
non-empty — the live 19 Dec failure; verified passing standalone, full
12-scenario rerun pending quota). Failures in the last full run:
`q41` minimum-CGPA (sources miss UG Manual p.22 — same miss in offline
recall@5; q01 passed this run), and `transcript_split_holidays` (answer
lists only the Winter&Summer 2027 calendar; the Monsoon 2026 holidays are
crowded out at top_k=3). Both tracked as known backlog, not hidden.

## 5. Offline audits (no LLM, no Cloudflare quota)

Run with local embeddings (`EMBEDDING_BACKEND=local`, sentence-transformers;
see DEPLOYMENT §4). Scripts used for the 19 Dec measurements:

- **Chunk-token audit**: encode every active `chunks.content` with the real
  BGE tokenizer. Before the fix: 61/772 chunks >510 tokens (max 3,237).
  After tokenizer budgeting: **0 over 510** at both caps tested
  (350-token cap: max 350, 1,059 chunks; adopted 450-token cap: **max 450,
  902 chunks** — see §6 chunk-size experiment).
- **Recall@k audit**: for golden questions with an expected page (55
  targets), embed the (STT-normalised, synonym-expanded) question locally,
  call `search_chunks(..., top_k=5)`, score page-in-top3/top5 by the same
  rules as `run.py`. Result at the then-current 350-token cap: **@3 85.5% (47/55) → @5 90.9% (50/55)** (450-cap comparison in §6),
  rescued q03/q08/q42. Note: excludes catalogue injection, so pure-chunk
  recall understates pipeline recall for credit questions (q59 is a
  catalogue hit in-pipeline despite missing here).
- **Parity check**: embed identical texts locally and via Cloudflare
  (`pooling="cls"`, verified `pooling_mode='cls'` in sentence-transformers):
  **cosine 1.00000 on 5/5 texts**. This is what makes local-ingest /
  Cloudflare-query (and the backup account) safe to mix.

## 6. Retrieval top_k decision (measured, keep 3)

Offline recall@5 beats @3 by +5.5 pts, but the answer-level A/B on a
12-question subset (q03, q08, q42, q55, q56, q36, q58–q61, q63, q68; local
server, backup embeddings) scored **top3 9/12 vs top5 8/12**: the recalled
pages (q03/q08) still didn't convert to correct answers, and q42 flipped to
fail with extra distractor context. Decision: **keep `RETRIEVAL_TOP_K=3`**
(both tiers; DB `retrieval_config.top_k` also 3). Revisit only with a
reranker in the loop (candidate-20 → rerank → top-3), which targets
precision instead of diluting context. Cost of top5 would also have been
~+450 LLM input tokens/turn on the voice tier.

**Chunk-size experiment (19 Dec 2026, adopted 450):** same offline recall
method in a scratch table (live-index copy reproduced 85.5%/90.9% exactly,
validating the method), then re-chunked at 450 true tokens (260 for
regulation/handbook): **recall@3 87.3% (48/55), @5 94.5% (52/55)** vs
350-cap 85.5%/90.9%, with 902 chunks instead of 1,059. Answer-level check
on the same 12-question subset after local re-ingest at 450: **10/12**
(vs 9/12 at 350; q03/q60 fail — within LLM nondeterminism, but
non-negative on every metric). **Adopted 450/260** (`chunk_pages` default
450/65; ingest regulation/handbook 260/52). Live token audit after:
max 450, 0/902 > 510.

## 7. Cloudflare quota handling in evals

- Embeddings degrade gracefully without Cloudflare (FTS-only), so evals
  *run* during exhaustion but numbers are **not comparable** to hybrid runs.
  Label any such run with its mode.
- Backup account: set `CLOUDFLARE_ACCOUNT_ID_BACKUP` /
  `CLOUDFLARE_API_TOKEN_BACKUP`. Runtime embedders (`agent/retrieval.py`,
  `web/src/lib/embeddings.ts`) retry once on primary HTTP 429. For a local
  measurement run, override the primary vars with the backup pair in the
  server process env instead.
- Ingest needs no Cloudflare at all: `EMBEDDING_BACKEND=local`.
- Eval embedding spend is negligible (~70 short queries); Groq's LLM quota
  is the binding constraint — keep `--delay-seconds ≥3`.

## 8. Citation provenance (voice tier)

`CampusVoiceAgent.record_cited_sources()` parses/validates `[S#]` markers
once per reply and records cited sources, the `unverified` flag, and
numbers unsupported by cited sources on the agent; `main.py` publishes that
record to the client and into `call_turns.citations`. Source questions
answer from the previous turn's **cited** sources. Catalogue citations are
attached by quoted course code (`catalogue_sources_mentioned`) even when
the LLM omits markers — structured facts are code-verified at ingest, so
their citations need not depend on model compliance. Prompt wording is
marker-first (migration 014). Honest limit: voice audio streams before the
full reply exists to validate, so a marker-less prose answer is still
spoken (recorded + logged loudly, amber badge in UI), while catalogue
answers are always cited.

## 9. Known backlog (documented, not hidden)

- Retrieval miss: q41 minimum-CGPA Hinglish (UG Manual p.22 not retrieved;
  q01 English passed in the final run).
- Final-run failures (snapshot): q03, q10, q16, q17, q23, q45 — grounding/
  formatting class; individual questions move between runs.
- Voice: split-holiday scenario needs both calendar docs in top sources.
- **Optional: reranker.** A cross-encoder rerank step (`bge-reranker-base`,
  already on Cloudflare Workers AI) between candidate-20 and top-3 is the
  main remaining retrieval upgrade: it re-scores each candidate against the
  question jointly, which fixes the class where a wrong document's chunk
  outscores the right one (e.g. Courses of Study table chunks beating UG
  Manual rules pages on credit questions). Cost: one extra API call per
  turn (~+150–400 ms on a ~2 s turn, more neuron spend per query) — mitigate
  by reranking top-10 only and/or only when top scores are close, with the
  backup-account 429 fallback. No schema change; flag-flippable. Wire it,
  re-run the 70-question gate, and keep it only if page-in-top3 improves.
  See §6 for why top-5 alone was not kept.
- Programme-table pages (Courses of Study pp.21–60) remain scrambled from
  pdfplumber layout; credit questions bypass them via the catalogue, but
  programme-structure questions still depend on those chunks.
