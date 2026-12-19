# Architecture & Documentation Decisions (`voxcite`)

Recorded: 16 December 2026

This file tracks where current official provider documentation differs from (or clarifies) the original design doc (`Design Doc IIT Bhilai Academic Voice Agent (Web).md`), along with implementation choices made during build milestones.

---

## 1. Discrepancies & Clarifications from Official Docs (Checked 16 Dec 2026)

### 1.1 LiveKit Agents Python SDK (`livekit-agents == 1.9.3`)
- **Turn handling & interruption options moved into `TurnHandlingOptions`:**
  Top-level `AgentSession` keyword arguments (`turn_detection`, `false_interruption_timeout`, `resume_false_interruption`, `preemptive_generation`) are consolidated under `TurnHandlingOptions` (`turn_handling=...`).
- **`preemptive_generation` is ON by default:**
  In `livekit-agents==1.9.3`, `PreemptiveGenerationOptions.enabled` defaults to `True`. Per Design Doc §7 ("off at first, because discarded drafts waste tokens"), we explicitly pass `preemptive_generation={"enabled": False}`.
- **`livekit.plugins.turn_detector` is deprecated in favor of `livekit.agents.inference.TurnDetector`:**
  Importing `livekit.plugins.turn_detector` emits a `DeprecationWarning`. `livekit.agents.inference.TurnDetector(local_fallback=True)` automatically uses LiveKit Inference `v1` in hosted/dev mode (at no extra credit cost on LiveKit Cloud) and degrades/falls back to local `v1-mini` (~450 MB RSS) if cloud inference is unavailable or credentials are missing. We also allow overriding via `TURN_DETECTOR_VERSION` (`auto`, `v1`, `v1-mini`).
- **Worker entrypoint pattern:**
  `livekit-agents==1.9.3` uses `server = AgentServer()` and `@server.rtc_session(agent_name=...)` with `cli.run_app(server)`.

### 1.2 LiveKit Token Dispatch & Client SDK
- **Explicit agent dispatch in JWT (`@livekit/protocol` & `AccessToken.roomConfig`):**
  In `livekit-server-sdk`, the token property is `at.roomConfig` (not `roomConfiguration`, which appears in some older/unofficial guides), taking `RoomConfiguration` and `RoomAgentDispatch` from `@livekit/protocol`. Per LiveKit docs, `roomConfig` on a token only takes effect **when the room is first created**; if a room already exists, it is ignored. Therefore `/api/session` generates a unique `roomName` per session (`vox-${callId}`).
- **LiveKit CLI (`lk`) requirement:**
  `lk` is not pre-installed on this machine. Deploying `/agent` to LiveKit Cloud (`lk cloud auth`, `lk agent create --region ap-south`) requires installing `livekit-cli` (e.g. `brew install livekit-cli`).

### 1.3 Deepgram STT & TTS
- **Aura-2 model identifier format:**
  Design Doc §3 names "Deepgram Aura-2, streaming, English" without a voice ID. Deepgram's API requires the full `[modelname]-[voicename]-[language]` format, e.g. `aura-2-thalia-en` (configurable via `TTS_MODEL`).
- **Nova-3 multilingual code-switching:**
  Confirmed: `model="nova-3"` with `language="multi"` supports code-switching across 10 languages including Hindi and English (Hinglish).
- **Indian-English STT tuning (measured 18 Dec 2026, branch `fix/indian-english-stt`):**
  Deepgram API A/B test with macOS en-IN TTS audio (Rishi voice, 6 phrases × 5 configs, pre-recorded API):
  `multi` without keyterms → "IIT Bhilari", "ad drop"; `multi` + keyterms fixed both and kept Hindi code-mix intact;
  pinned `en-IN` + keyterms was marginally better English but mangled a Hindi phrase. Decision: keep `language="multi"`,
  pass `language_hint=["en-IN","hi"]` (Nova-3 `multi` only — Deepgram rejects hints otherwise; env `STT_LANGUAGE_HINTS`,
  DB `model_config.stt_language_hints` overrides), domain `keyterm` biasing (incl. proven multi-word "add drop";
  "MOOC" tested fine without one), `smart_format=True`, `filler_words=False`. Accepted residual risk: phrase-level
  garbles still occur on noisy/fast speech — mitigated downstream (prompt + no-match message ask the user to repeat
  once instead of guessing) rather than with a custom correction dictionary. Alternative not taken: Sarvam STT plugin
  (LiveKit-supported, Indic-specialist) — revisit only if Hinglish/Hindi-dominant usage disappoints with hints on.
  Deploy note: `db/migrations/003_stt_robustness.sql` updates the seeded prompt/`model_config` on existing DBs
  (seed.sql is insert-on-conflict-do-nothing); after applying, the Redis `vox:agent_cfg:<slug>` cache (TTL 300s,
  also DELeted by admin routes) must expire or be deleted for sessions to pick up the new prompt.
- **User-selectable spoken language (18 Dec 2026):**
  Web switch ("I will speak in …") offers `auto` (multi + en-IN/hi hints, default), `en-IN`, `hi`, `bn`, `ta`, `te`, `mr`
  (all Nova-3 supported codes). Flow: `VoiceRoomClient` → `POST /api/session` (allowlist-validated, 400 on invalid) →
  job metadata `stt_language` → `stt_settings_for_choice()` in `agent/main.py` overrides DB/env STT settings for that
  session only. `language=hi` verified against the Deepgram API on Hindi test audio. Scope limit: this switches speech
  *recognition* only — replies remain spoken English, stated in the UI. Mid-call switching needs a
  reconnect, so the selector shows only before a call starts.
- **TTS voice switched to Flux Indian English (18 Dec 2026):**
  Aura-2 has no en-IN voice (en-US/GB/AU/PH only); user reported the US voice (thalia) saying "Bhilai" in an American
  accent. Measured via TTS→STT (en-IN) roundtrip on "Welcome to IIT Bhilai…": thalia → "IIT Byline";
  Flux Meena → "Bilay", Priya → "Villay", Naveen → "Bilay", **Rohan → "Bhilai" exactly with no keyterm crutch**.
  Phonetic respellings (Bheelai/Bhilaai/Bhilie) tested worse across voices ("Delhi", "Billy", "Vilai"), so no
  `text_transforms.replace()` was added — plain text + Indian voice is the robust fix. Default `TTS_MODEL` is now
  `flux-rohan-en` (male; female alternative `flux-meena-en` is one env/DB value away) via `deepgram.TTSv2`;
  `db/migrations/004_tts_indian_voice.sql` updates the DB-pinned `model_config` on existing deployments.
  Also added `CSE,ECE` to STT keyterms after a real user said "CSE" and STT returned "NCSE" (clean TTS audio tests
  already passed, so this is cheap insurance for real-mic audio, not a measured fix).
- **Contextual garble recovery instead of scaling the keyterm list (18 Dec 2026):**
  Deepgram caps keyterms at 100 terms / 500 tokens, and enumerating every possible mishearing does not scale —
  a human listener instead uses context. Layered design: (1) small curated keyterm list stays as first-pass biasing
  (11 terms, far under cap); (2) when retrieval finds nothing (the garble signature), a fast LLM
  (`gpt-oss-20b`, `reasoning_effort="low"` — Groq rejects `"none"` for gpt-oss, verified live) rewrites the transcript
  as most likely intended, in IIT Bhilai domain context with few-shot examples; retrieval retries once with the
  rewrite and the main LLM is told the interpretation. Measured live on reported garbles: NCSC→CSE ✓, ad-drop→add/drop ✓,
  clear questions unchanged ✓, pure nonsense ("tera is a bad manner") mostly returned unchanged. The 120B model was
  rejected for this job: it hallucinated confident wrong rewrites for nonsense input. Deterministic guard
  (`_shares_enough_tokens`, content tokens, stopwords excluded) rejects rewrites retaining <1/3 of original content
  tokens. Cost is failure-path only (~0.3–1s); successful turns are untouched. Known limit: a pure-Devanagari garble
  rewritten to English would fail the token guard and fall back to ask-to-repeat (same as before this change).
- **"Bhilai" TTS aspiration has no Deepgram fix; chat-state fixes (18 Dec 2026):**
  User still heard "bilai" (unaspirated) after the Rohan switch. Measured pronunciation *rates* (5 fresh TTS samples
  per candidate, raw en-IN STT without keyterm crutch): Rohan plain "Bhilai" → 0/5 exact sentence-initial
  (Bilai/Billi/Billai/Bilay), 2/5 in "Welcome to IIT…" context; respellings (Bhie-lai, Bheelai, Bhilaai, double-h,
  Devanagari भिलाई) all worse (0/5, incl. "Delhi"/"Billy"); Meena similar. Conclusion: Flux TTS is generative — the
  aspirated /bʱ/ is not reliably producible via text+voice choice on Deepgram, and respelling hacks measurably hurt.
  Plain "Bhilai" + Rohan remains the best Deepgram option; deterministic pronunciation would need a phoneme-capable
  provider (Cartesia `<<IPA>>` via `text_transforms.replace()`, or Sarvam's pronunciation dictionary) + new API key —
  deferred pending user decision. Aggravating_ops factor found: two agent workers were registered simultaneously
  (a stale background worker from debugging + the user's), so calls randomly hit old/new voices.
  Chat-state fixes from the same transcript: (1) short follow-up turns (≤4 tokens) prepend the previous user question
  to the retrieval query — previously "That's what" searched alone, failed, and the agent contradicted its own
  placement-policy answer from the prior turn; (2) meta requests (spell/pronounce/say-a-sentence/repeat) skip
  retrieval entirely (`is_meta_request`), removing the spurious "One moment." filler + ~3s wait before trivial
  language-play replies. Substantive turns keep the filler (real retrieval latency).
- **Mid-sentence splits: dynamic endpointing + patient turn detector (18 Dec 2026):**
  Users pausing mid-sentence to think were split into multiple turns. Fixes per LiveKit turn-detector docs:
  endpointing `fixed`→`dynamic` (adapts within [min,max] to the speaker's measured pause statistics; Python-only),
  `max_delay` 4.0→6.0s, and `TurnDetector(unlikely_threshold={"en":0.5,"hi":0.5})` (higher = more patient).
  Trade-off accepted: slightly longer waits for fast speakers.
- **Regional-language voice replies (18 Dec 2026):**
  The spoken-language switch now also selects the reply voice on Deepgram Flux: hi→`flux-arjun-hi`, bn→`flux-mamun-bn`,
  ta→`flux-gokul-ta`, te→`flux-pavan-te`, mr→`flux-pratik-mr` (auto/en-IN keep the configured English voice, default
  Rohan). Verified intelligible via TTS→STT roundtrip in hi/bn/ta. Per-turn system instruction makes the LLM reply
  entirely in the chosen language with numbers/dates as words (bn/ta/te/mr Flux voices are early access without
  digit normalization; hi is mature). Retrieval still runs on the (possibly native-script) transcript — Gemini
  embeddings are multilingual; English FTS simply won't match, vector path carries it.
- **Sarvam pricing (checked 18 Dec 2026, sarvam.ai/api-pricing):**
  Signup grants ₹100 free credits (never expire, no card); pay-as-you-go has no monthly fee — STT ₹0.49/min,
  Bulbul v4 Flash TTS ₹2.00/1,000 chars, Bulbul v3 ₹3.00/1,000 chars. Enough for ~16 sample calls free; remains the
  fallback option for deterministic pronunciation (dictionary) / full Indic STT if Deepgram limits bite.
- **Auto-mode language mirroring + localized filler + homepage doc links (18 Dec 2026):**
  In Auto/en-IN sessions the reply language is now detected per user turn from the transcript's Unicode script
  (Devanagari→Hindi, Bengali, Tamil, Telugu; ≥3 script codepoints) and the TTS voice is swapped mid-session via the
  official `Agent.update_options(tts=...)` API (verified in installed 1.9.5; activity reads `agent.tts` per
  generation). Explicit switch choices are never overridden; mirroring is sticky once triggered; roman/Hinglish
  (Latin) stays English-voiced by design. The "One moment." filler is now spoken in the reply language
  (`filler_phrase`) and its delay raised 1200→2500ms — measured cause of filler-on-every-turn was remote-DB
  retrieval consistently exceeding the old 1.2s threshold. Homepage links the five official documents from
  `ingest/documents.yaml` (same URLs retrieval cites). Remaining known splits: dynamic endpointing adapts after
  observing pauses, so early-session splits can still occur; the contextual follow-up search makes them harmless
  for retrieval correctness.
- **Sarvam-inspired light redesign + schedule-programs doc (18 Dec 2026):**
  UI restyled after sarvam.ai's design language (studied from the live site's markup, no assets copied): light mist
  background `#FBFBFD`, ink navy `#1E2033` gradient pill buttons, indigo hairline eyebrows with gradient fades,
  serif display headings (Fraunces via `next/font`, body Inter — standing in for Sarvam's proprietary Matter/Season
  Mix), soft indigo radial hero glow, white cards with slate-200 borders. Applied to homepage (rewritten as a
  Sarvam-style hero with language chips + official-docs card list), voice room, text chat, source cards, help
  request box, and about page; admin console intentionally untouched. Verified via screenshots of `/`, `/a/academic`,
  `/about`. Also added IIT Bhilai "New Schedule of Programs"
  (iitbhilai.ac.in/index.php?pid=new_schedule_programs) to the homepage links and `ingest/documents.yaml`
  (citable after next ingest run).
- **Courses of Study structured ingestion (18 Dec 2026):**
  The `new_schedule_programs` URL serves a 208-page PDF ("Courses of Study", Oct 2026, applicable 2023 batch onwards):
  credit rules, then per-program curriculum tables (BTech/MTech/MSc/PhD by discipline), then course descriptions.
  Ingested as ONE document `Courses of Study` (type `curriculum`; per-discipline entries would duplicate the same
  URL/sha). Two ingestion fixes were needed: (1) heading inference now accepts short Title-Case program headings
  ("BTech in Computer Science and Engineering") and rejects course-code listing lines — previously chunks were
  prefixed with garbage headings ("CSL100 CYP102…", "S C C C C"); all program headings now resolve correctly.
  (2) Ingest now reopens the Postgres connection if Neon dropped it during long fetch/embed phases (reproduced:
  connection lost mid-transaction on first attempt; rollback also guarded). Result: 208 pages → 348 chunks,
  46 table pages, 5 OCR-flagged. retrieval verified live: CSE sem-3 → p22 (cos 0.81), MTech DS credits → p45 (0.85),
  EE curriculum → p26 (0.81). Known cosmetic issue: rotated semester-table header rows extract reversed
  ("re ts e m e S" = "Semester"); body cells (codes/names/credits) are correct, so retrieval/answers are unaffected.
  Existing documents keep old headings until re-ingested.
- **Operator console light redesign + creator credit (18 Dec 2026):**
  Admin console brought into the same Sarvam-inspired light system as the public pages (palette token swap;
  screenshot-verified login). Creator attribution now reads "Built by Swarnadip Kar · IIT Bhilai CSE 2027 ·
  DUGC CSE Representative (2025–2027)" with GitHub link (github.com/Swarnadip-Kar/VoxCite) in the voice-room banner,
  homepage disclaimer, about footer, admin footer, and README — replacing "unofficial student project" phrasing
  (privacy warning text retained). Also fixed stale "Aura-2" references in about/README to Flux TTS.
- **$200 free credit (rechecked 18 Dec 2026, deepgram.com/pricing):**
  Confirmed: $200 one-time Pay-As-You-Go credit, no card required, no expiration — and **no recurring free
  tier**: after the credit, PAYG rates apply and a payment method is required to continue. Rates for this
  stack: Nova-3 Multilingual streaming $0.0058/min + Keyterm Prompting add-on $0.0013/min (agent uses
  keyterms), Flux TTS $0.045/1k chars (promo-matched $1:$1 up to $500 through 31 Dec 2026). Rough burn at
  the LiveKit free cap (1,000 agent-min/month): ~$7 STT + ~$14 TTS ≈ $21/month → the $200 lasts roughly
  9–10 months at maximum free-tier usage. Do not add a card unless paying is intended.

### 1.4 Groq Models & Free-Tier Limits
- **Llama 3.1 8B / 3.3 70B free-tier retirement:**
  Confirmed: Groq decommissioned `llama-3.1-8b-instant` and `llama-3.3-70b-versatile` for free and developer tiers on 16 August 2026. Active models include `openai/gpt-oss-120b` and `openai/gpt-oss-20b`.
- **Groq free-tier rate limits vary / lower than doc estimate:**
  Design Doc §4 assumes `30 RPM, 1,000 RPD, 8,000 TPM, 200,000 TPD` per `gpt-oss` model. Current Groq documentation shows `10 RPM / 100 RPD` for `openai/gpt-oss-120b` in some free-tier tables and `30 RPM / 1,000 RPD` in others. Do not assume 30 RPM / 1,000 RPD without verifying `console.groq.com -> Settings -> Limits`; handle HTTP 429 and fallback models gracefully.

### 1.5 Embeddings: Gemini (retired) → Cloudflare Workers AI (18 Dec 2026)
- **Gemini retired:** `gemini-embedding-2` free-tier quota (HTTP 429, per-project
  daily cap) was burned by repeated eval runs, degrading retrieval to FTS-only.
  Gemini embeddings are removed from ingest, agent, and web entirely
  (`GOOGLE_API_KEY` remains only for the LLM Gemini fallback in `llm.ts`).
- **Current model:** `@cf/baai/bge-base-en-v1.5` on Cloudflare Workers AI —
  768-dim (matches `vector(768)`, no schema migration), 6,058 neurons per 1M
  input tokens against a 10,000-neuron/day free allocation (~40k–110k typical
  queries/day, effectively uncapped at this deployment's volume).
- **Pooling `cls` everywhere** (ingest + agent + web must match exactly; `mean`
  is Cloudflare's default but lives in a different vector space).
- **Rollout order:** re-ingest the corpus with bge embeddings before relying on
  vector scores — bge query vectors against old Gemini document vectors are
  meaningless (migration 010 updates `retrieval_config.embedding_model`;
  `ingest.py --force` bypasses the content-hash skip for this).
- **Gate floors re-measured for bge (18 Dec 2026, golden 52q, raw queries):**
  answerable cosines mostly ≥0.64 (min q20 0.580 backed by FTS 0.509; raw
  Hinglish q42 0.585/FTS 0.003 is the one casualty — the served path
  LLM-rewrites it first), unanswerable/injection ≤0.632 with FTS ≤0.0074.
  Floors set to cosine ≥0.62 OR FTS ≥0.008 (was 0.35 on Gemini, which would
  leak nearly everything under bge).

### 1.6 Neon & Upstash Free-Tier Quotas (for M2/M4/M5)
- **Neon:** 100 CU-hours/month, **1 GB** storage per project, auto-suspends after 5 idle minutes.
  Connection strings by consumer: **pooled endpoint** (host contains `-pooler`) for the Vercel web app
  (serverless functions open many short-lived connections; Neon console → Connection string → Pooled);
  **direct endpoint** for the Python agent, local dev, and `db/migrate.py` (DDL/migrations must not go
  through the transaction-mode pooler).
- **Upstash Redis:** **500,000 commands/month**, **250 MB** storage.

### 1.7 Items resolved 18 Dec 2026 (were: unclear/underspecified for later milestones)
1. **30-day transcript deletion (§13):** Implemented — `POST /api/admin/retention` (admin-auth) deletes `calls` older than 30 days; `call_turns` cascade, `help_requests` preserved via `on delete set null` (migration 002). Operator-triggered from admin console ("Purge >30d"); no cron scheduler (Vercel free tier). Verified 18 Dec 2026 in a rolled-back transaction against live DB (delete + cascade + preserve + recent-survives all correct).
2. **Admin login route (§12 vs §13):** Implemented — `/api/admin/login` + `/api/admin/logout` with signed HTTP-only cookie.
3. **Document applicability (§8, §17):** Confirmed for all six documents in `ingest/documents.yaml` + DB (migration 008). UG Manual was the last `unconfirmed`: official PDF metadata CreationDate 2024-07-22 (2024-25 edition), full-text scan found no batch restriction stated → `all UG batches (no restriction stated)` / `2024-25`. Re-confirm if the institute publishes a newer edition.

- **Banner to friendly footer + header polish (18 Dec 2026):**
  The amber top warning banner on the voice room was removed at user request; credit + GitHub + a friendly
  "verify dates/rules with the academic office; avoid sharing personal details" reminder now live in a quiet
  footer. Headers (voice room + admin) became sticky glass (`bg-white/70 backdrop-blur`) with gradient icon
  chips and fading indigo hairlines; voice page gained ambient indigo/blush radial glows; homepage headline
  "cited" gets an indigo gradient and doc rows a hover wash. Screenshot-verified.
- **LLM roles swapped after measured A/B; endpoint floor 0.5s (18 Dec 2026):**
  Bench on 8 golden factual questions with real retrieval + agent-identical grounded prompt:
  120B facts 5/8 (2× HTTP 429 TPM errors, 1 narrow-space false miss), TTFT median 743ms;
  20B facts 7/8 (1× 429), TTFT median 669ms, total 699ms vs 817ms. Equal quality where answered,
  ~75-120ms faster, and 120B's 8k TPM free-tier budget is better spent as fallback. Primary is now
  `gpt-oss-20b`, fallback `gpt-oss-120b` (code defaults, env, seed, migration 006 applied+verified in DB;
  garble-rewrite LLM pinned explicitly to 20B independent of roles). Gain is modest — most turn latency is
  retrieval embedding (~1s, Gemini) and the 0.8s endpointing floor, now 0.5s (dynamic endpointing lower bound;
  reversible via ENDPOINT_MIN_DELAY). Full 50-question golden run via evals/run.py remains the release-gate
  check for the swap at scale.
- **Per-turn language mirroring, casual Hindi, count guidance, embed session (18 Dec 2026):**
  Transcript review showed Auto mirroring was sticky: after one Hindi turn, later English questions still got
  Hindi replies in the Hindi voice. Mirroring is now per-turn (last-prompt language wins; Latin turns flip back
  to the base English voice via `Agent.update_options`), explicit switch choices remain sticky-by-design.
  Hindi replies use a casual everyday register (Hinglish-mixed technical terms, Devanagari script) instead of
  formal/shuddh Hindi per user preference. Count/total questions ("how many courses in total?") get a prompt rule:
  explain what sources list (categories/catalogue sections) with citations + offer help request, never invent a
  number (migration 005). Latency: retrieval measured ~1.25-1.5s/turn (Gemini embedContent dominates; Neon RRF
  the rest). Persistent aiohttp embedding session (loop-keyed singleton) removes per-turn TLS setup — measured
  gain small (~0-300ms, within noise) because the API call itself dominates. Remaining budget: endpointing floor
  0.8s, turn-detector inference, Groq 120B TTFT (~0.6-1.2s, biggest single lever; 20B primary is an env-only A/B
  via golden evals if felt needed).
- **Pre-merge verification of `fix/indian-english-stt` (18 Dec 2026):**
  Python tests 67 passed, web unit tests 8 passed, lint + production build clean. Golden eval rerun
  (see `docs/results.md`): 49/50 with all gates passing after fixing the non-`www` Courses of Study URL
  (migration 007) and two grader-staleness items (`q15`/`q16` expected pages, `q48` quoted-token false
  positive). `q38`/`q40` batch-dependent items flip pass/fail across runs — known nondeterminism, not
  chased further here. Branch merged to `main` after this verification.
- **Calendar PDF extraction, complete holiday-list chunking, applicability metadata, and web-chat parity (18 Dec 2026):**
  Live transcript review exposed four stacked issues: (1) splitting calendar holidays into 1-holiday micro-chunks caused `"dates for holidays this year?"` to retrieve only 3 of 17 holidays (`top_k=3`) and claim those were the only ones; (2) Academic Calendar PDFs had Cyrillic homoglyphs (`PROРНЕТ МОНAMMAD'S`), Unicode hyphens, raw+table duplication, and lacked explicit Mid-Semester break dates inside the holiday summary; (3) `Students' Handbook (July 2023)` (with noisy 1-column page-border boxes) outranked `UG Manual` p.27 on leave policy without showing its `applies_to: up to 2022-23 Winter` scope in `SOURCES`; and (4) `api/chat` lacked Hinglish/garbled query rewriting and leaked cited sources on refusals.
  Fixes shipped & verified: structured Academic Calendar extraction (`_format_academic_calendar_page`) emitting one complete 17-holiday summary per calendar (with scheduled Mid-Semester break dates + homoglyph normalization); 1-column layout-box filter (`_is_real_table`), carry-over section headings, numbered-section splitting, and 200-token chunking for `UG Manual`; `"holiday(s)"`, `"leave"`, `"pujo"`, `"durga puja"`, `"this/current year"` query expansion (guarding generic `"vacation"` expansion when a specific festival is named); `applies_to`/`academic_year` surfaced in `SOURCES` headers + migration `011_calendar_and_applicability.sql`; split-turn fragment context (`len <= 6` after short incomplete turn) + Gemini OpenAI-compatible LLM fallback in `agent/pipeline.py`; and `rewriteQueryForRetrieval` + refusal-citation stripping (`isNotFoundRefusal`) in `web/`. Verified with 86 Python unit tests, 13 Node unit tests, 11/11 `voice_eval.py`, and 50/57 (`page_in_top3 94.6%`, `answer_supported 86.5%`, all 5 release gates passing) on `evals/run.py`.

- **Chunking/STT/course-catalogue/provenance overhaul (19 Dec 2026):**
  Live transcript failures (CSL606 answered for "data structures", "leaf policy"/"UGBTEC"/"credit score" garbles unanswered, correct credit answers stored unverified with no citations) traced to four structural causes, fixed in layers: (1) per-course chunks — course-description pages split into one chunk per course headed `CODE Title, N Credits (L-T-P)` with continuation carry-over, table pages untouched; (2) STT confusion normalisation in both tiers (`leaf→leave` before policy words, `UGBTEC→UG BTech`, `CSC/NCSC→CSE`, `credit score(s)→credits`, bare `score` appends `credits course` unless CGPA/marks context) with the repaired wording told to the LLM, not just appended to search; (3) structured course catalogue (migration 012): 388 code-verified rows parsed from headers at ingest, injected as the first cited sources for credit questions in both tiers, surfacing ambiguity (CSL202 + MAL504 + CSL606) instead of silently returning a near-match — queries no longer depend on chunk ranking or embedding quota for catalogue facts; (4) provenance recorded as data (`record_cited_sources`): markers parsed/validated once per reply, cited sources + unverified flag + unsupported numbers stored per turn, source questions answer from *cited* (not merely retrieved) sources. Audio still streams before validation can complete (inherent to voice), so unverified replies are recorded/logged loudly rather than blocked.
  Follow-ups same day: BGE-token budgeting (the 512-token truncation wall — live audit found 61/772 chunks >510 true tokens under whitespace-word budgeting; now metered with BGE's own tokenizer, table headers repeated on continuation slices, dot-leader runs split); 450-token cap adopted over 350 by measured recall experiment (see EVALS.md §6); local embedding backend for ingest (`EMBEDDING_BACKEND=local`, same weights/CLS pooling, parity cosine 1.00000 vs Cloudflare) bypassing the daily neuron quota; backup-Cloudflare-account fallback in both runtime embedders (retry once on HTTP 429); retrieval `top_k` measured keep-at-3 (recall@5 +5.5pts did not convert to answer gains, 9/12 vs 8/12 A/B); optional next step documented in EVALS.md §9: Cloudflare `bge-reranker-base` between candidate-20 and top-3 (+150–400 ms/turn, neuron cost, no schema change — keep only if the 70q gate improves); catalogue citations attached by quoted course code when the LLM omits markers (live failure: correct CSL202/MAL504 answer, zero `[S#]`, stored unverified) plus marker-first prompt wording (migrations 013–014). Golden set gained its first Courses of Study coverage (q58–q70) — the original 57q set had none, which is how the near-match shipped.

---

## 2. Project Naming & Structure
- Project directory and package name: **`voxcite`** (neutral name suitable for public GitHub hosting without naming the institute in the repo/package name).
- **PDF Extraction Library (`pdfplumber` vs PyMuPDF):**
  Design Doc §3 notes PyMuPDF is AGPL-licensed and suggests `pdfplumber` if AGPL does not suit the repository. We use MIT-licensed `pdfplumber` in `/ingest`, plus `truststore` so Python uses the OS certificate store for institutional TLS chains (e.g., `www.iitbhilai.ac.in`).
- **Database Client (`/web`):**
  Uses `pg` (`node-postgres`) with a small singleton pool (`max: 3`, no keep-alive pings) so `/web` works identically against Neon Postgres (`sslmode=require`) or any standard pgvector Postgres instance.
