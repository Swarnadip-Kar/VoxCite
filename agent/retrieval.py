from __future__ import annotations

import asyncio
import logging
import math
import os
import re
import difflib
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import aiohttp

from db import open_async_pg

logger = logging.getLogger("voxcite.agent.retrieval")

_ZERO_WIDTH_RE = re.compile(r"[\u200B-\u200D\u2060\uFEFF]")
# Accepts plain [S1] plus translated/wordy variants the LLM produces in
# non-English replies ("[स्रोत S1]", "[source S1]") so they still parse as
# citations instead of leaking through as raw text / unverified answers.
_MARKER_GROUP_RE = re.compile(r"\[\s*(?:[^\[\]\d]{0,24}?\s+)?(S\d+(?:\s*,\s*S\d+)*)\s*\]")


def normalize_model_text(text: str) -> str:
    text = _ZERO_WIDTH_RE.sub("", text)
    return (
        text.replace("\u00a0", " ")
        .replace("\u202f", " ")
        .replace("\u3010", "[")
        .replace("\u3011", "]")
        .replace("\uff3b", "[")
        .replace("\uff3d", "]")
    )


# --- Institute-name repair (speech-to-text often garbles "Bhilai") ---------------------
_KNOWN_OTHER_IITS = frozenset(
    "delhi bombay mumbai madras chennai kanpur kharagpur roorkee guwahati hyderabad indore "
    "bhubaneswar gandhinagar jodhpur patna ropar mandi jammu tirupati dhanbad palakkad goa "
    "dharwad bhu varanasi".split()
)
_BHILAI_ALIASES = frozenset(
    {
        "bhilai", "bilai", "bhilay", "bilay", "vilay", "vilai", "bhilaee", "bhilei", "billy", "bli",
        "bhai", "bhai lai", "bhai lie", "be lie", "bee lie", "blue eye", "blue i", "blue ai",
        "blue a", "bhi lie", "bhi lai", "bee lai", "build eye", "bill eye",
    }
)
_IIT_RE = re.compile(
    r"\b(?P<iit>I\.?\s?I\.?\s?T\.?)\s+(?P<w1>[A-Za-z]+)(?:\s+(?P<w2>[A-Za-z]+))?",
    re.IGNORECASE,
)
_SMALLTALK_RE = re.compile(
    r"^(?:hi|hello|hey|hii+|good (?:morning|afternoon|evening)|thanks?(?: you)?|thank you(?: so much)?|"
    r"ok(?:ay)?|cool|great|nice|bye|goodbye|see you|yes|yeah|yep|no|nope|sure|got it|alright|"
    r"how are you|who are you|what can you do|help)(?:[\s,.!?]+(?:there|assistant|please|again|so much))*[\s.!?]*$",
    re.IGNORECASE,
)


def _is_bhilai_like(candidate: str) -> bool:
    c = candidate.lower().strip()
    if c in _KNOWN_OTHER_IITS:
        return False
    if c in _BHILAI_ALIASES:
        return True
    squashed = c.replace(" ", "")
    return len(squashed) >= 4 and difflib.SequenceMatcher(None, squashed, "bhilai").ratio() >= 0.7


def normalize_institute_name(text: str) -> str:
    """Rewrite misheard 'IIT <garbled>' as 'IIT Bhilai' (this deployment serves one institute)."""

    def _repl(m: re.Match[str]) -> str:
        w1, w2 = m.group("w1"), m.group("w2")
        if w1.lower() in _KNOWN_OTHER_IITS:
            return m.group(0)
        if w2 and _is_bhilai_like(f"{w1} {w2}") and f"{w1} {w2}".lower() in _BHILAI_ALIASES:
            return "IIT Bhilai"
        if _is_bhilai_like(w1):
            return "IIT Bhilai" + (f" {w2}" if w2 else "")
        return m.group(0)

    return _IIT_RE.sub(_repl, text)


def strip_institute_for_search(text: str) -> str:
    """Drop 'of/at IIT Bhilai' from the retrieval query; every indexed document is already Bhilai's."""
    stripped = re.sub(r"\b(?:of|at|in|for|from)?\s*IIT\s+Bhilai\b", " ", text, flags=re.IGNORECASE)
    stripped = re.sub(r"\s{2,}", " ", stripped).strip(" ?.,")
    return stripped if len(stripped.split()) >= 2 else text


# --- Speech-to-text confusions seen in live transcripts ---------------------------------
# Unlike the synonym expansion below (which only APPENDS search terms), these are
# unambiguous misheard words, so they are rewritten in the query itself and the LLM is
# told what the user actually said (see pipeline.on_user_turn_completed).
_STT_CONFUSIONS: tuple[tuple[re.Pattern[str], str], ...] = (
    # "leaf policy" -> "leave policy" (only before a word that makes the meaning clear)
    (
        re.compile(
            r"\bleaf\b(?=\s+(?:policy|policies|rules?|application|request|days?|of absence|"
            r"entitlements?|during|for|in|without)\b)",
            re.IGNORECASE,
        ),
        "leave",
    ),
    # "UGBTEC", "UG BTec", "ug b tech", "U.G. B.Tech" -> "UG BTech"
    (re.compile(r"\bu\.?\s?g\.?\s?b\.?\s?te[ck]h?\b", re.IGNORECASE), "UG BTech"),
    # "CSC", "NCSC", "C S E" -> "CSE" (the documents only ever say CSE)
    (re.compile(r"\b(?:n?csc|c\.?\s?s\.?\s?e\.?)(?=\W|$)", re.IGNORECASE), "CSE"),
    # "credit score(s)", "credit points", "credit marks" -> "credits"
    (re.compile(r"\bcredit\s+(?:scores?|points?|marks?)\b", re.IGNORECASE), "credits"),
)


def normalize_stt_confusions(text: str) -> str:
    """Rewrite words speech recognition (or a typo) reliably gets wrong for this domain."""
    for pattern, replacement in _STT_CONFUSIONS:
        text = pattern.sub(replacement, text)
    return text


# Colloquial festival names users speak ("Puja vacation") rarely appear verbatim
# in official documents, which say "Dussehra / Vijaya Dashmi" within the
# "Mid-Semester break" window. ILIKE over all chunks finds zero "Puja" hits,
# so FTS can never match and the dense holiday-list chunk stays unretrieved.
# Appending synonyms to the SEARCH text only (never displayed text) fixes
# both FTS matching and the query embedding direction.
_HOLIDAY_SYNONYMS = {
    "puja": "durga puja dussehra vijaya dashami mid-semester break",
    "pujo": "durga puja dussehra vijaya dashami mid-semester break",
    "durga puja": "dussehra vijaya dashami mid-semester break",
    "dussehra": "vijaya dashami puja mid-semester break",
    "dussehara": "vijaya dashami puja mid-semester break",
    "deepavali": "diwali",
    "diwali": "deepavali",
    "eid": "id-ul-fitr id-ul-zuha bakrid",
    "bakrid": "eid id-ul-zuha",
    "holiday": "institute holidays complete list",
    "holidays": "institute holidays complete list",
    "leave": "absence from institute vacation break",
    "leave policy": "absence from institute vacation intra-semester break inter-semester break",
    "minimum cgpa": "eligible for the award of btech degree",
    # Corpus-verified document phrases (calendar rows / UG Manual 2.5.2):
    # users say short/colloquial forms, documents say the long official ones.
    "midsem": "mid-semester examinations break",
    "endsem": "end-semester examinations",
    "end-sem": "end-semester examinations",
    "mid-sem": "mid-semester break examinations",
    "winter break": "inter-semester break vacation",
    "winter vacation": "inter-semester break vacation",
    "summer break": "inter-semester vacation summer break",
    "summer vacation": "inter-semester vacation summer",
    "christmas break": "christmas vacation inter-semester break",
    # Bare "vacation(s)" never appears as such in the calendar/UG Manual §2.5.2,
    # which say "Mid-semester break" / "inter-semester break (vacation)" — and
    # per-holiday chunks otherwise crowd out the chunk that actually answers
    # "what are the vacations called" (18 Dec 2026 eval q52).
    "vacation": "mid-semester break inter-semester vacation intra-semester break",
    "vacations": "mid-semester break inter-semester vacation intra-semester break",
}


_SPECIFIC_FESTIVAL_RE = re.compile(
    r"\b(?:puja|pujo|durga\s+puja|dussehra|dussehara|diwali|deepavali|eid|bakrid|holi|christmas)\b",
    re.IGNORECASE,
)


_SCORE_RE = re.compile(r"\bscores?\b", re.IGNORECASE)
_NON_CREDIT_SCORE_RE = re.compile(
    r"\b(?:cgpa|sgpa|cpi|spi|gpa|grades?|marks?|exams?|jee|gate|cutoff|rank|result|percentile)\b",
    re.IGNORECASE,
)


def expand_search_synonyms(text: str) -> str:
    """Append curated holiday/leave synonym terms and current year for 'this year' queries."""
    has_festival = bool(_SPECIFIC_FESTIVAL_RE.search(text))
    extra = [
        synonyms
        for term, synonyms in _HOLIDAY_SYNONYMS.items()
        if not (has_festival and term in ("vacation", "vacations"))
        and re.search(rf"\b{re.escape(term)}\b", text, re.IGNORECASE)
    ]
    if re.search(r"\b(?:this|current)\s+year\b", text, re.IGNORECASE):
        extra.append(str(datetime.now().year))
    # Users say "data structures score" / "credit score" for credits. Bare "score" is
    # appended-to rather than replaced because it can legitimately mean CGPA/marks.
    if _SCORE_RE.search(text) and not _NON_CREDIT_SCORE_RE.search(text):
        extra.append("credits course")
    return f"{text} {' '.join(extra)}" if extra else text


def is_smalltalk(text: str) -> bool:
    """Greetings, thanks and acknowledgements need no document lookup (and no filler phrase)."""
    return bool(_SMALLTALK_RE.match(text.strip()))


# Requests about language itself ("spell X", "say a sentence with the word Y",
# "how do you pronounce Z") need no document lookup either.
_META_REQUEST_RE = re.compile(
    r"^(?:spell\b|how do you (?:spell|pronounce)|pronounce\b|"
    r"say (?:a|the) sentence with (?:the word )?|repeat(?: after me)?\b)",
    re.IGNORECASE,
)


def is_meta_request(text: str) -> bool:
    """Spelling/pronunciation/repeat requests need no document lookup."""
    return bool(_META_REQUEST_RE.match(text.strip()))


# "What is the source of the answer?" / "Which document is that from?" refer to
# the PREVIOUS answer. Searching the question text itself finds nothing, and
# the LLM (which never sees past passages) wrongly denies the source exists —
# so the pipeline answers these from the previous turn's sources instead.
_SOURCE_QUESTION_RE = re.compile(
    r"(?:what|where|which)(?:\s+\w+){0,6}?\s+(?:source|citation|reference)\b"
    r"|\b(?:source|citations?)\s+(?:of|for)\s+(?:that|this|the|your)\b"
    r"|\bwhich\s+(?:document|manual|handbook|page|source)\s+"
    r"(?:is\s+(?:that|this|it)\s+from|did\s+you\s+(?:get|use|find)|are\s+you\s+quoting)\b"
    r"|\bwhere\s+did\s+you\s+(?:get|find|hear)\b"
    r"|\bshow\s+(?:me\s+)?(?:the\s+)?sources?\b",
    re.IGNORECASE,
)


def is_source_question(text: str) -> bool:
    """Questions asking for the source/citation of the previous answer."""
    return bool(_SOURCE_QUESTION_RE.search(text.strip()))


# Clarifying follow-ups ("What I wanted to know is for a UG BTech student",
# "And for the second semester?") only make sense with the previous question.
# The <=4-token prepend alone misses longer clarifications, so a failed first
# retrieval retries with prev+current when the turn carries a follow-up cue.
_FOLLOWUP_CUE_RE = re.compile(
    r"\b(?:that|this|those|these|same|also|too|wanted|want|meant|specifically|particularly)\b"
    r"|^\s*(?:and|so|what about|how about)\b"
    r"|\bfor\s+(?:a\s+|the\s+)?(?:ug|pg|btech|mtech|phd|bsc|msc)\b",
    re.IGNORECASE,
)


def is_followup_cue(text: str) -> bool:
    """True when the turn reads as a clarification/follow-up to a prior question."""
    return bool(_FOLLOWUP_CUE_RE.search(text.strip()))


@dataclass(frozen=True)
class SourceItem:
    id: str
    title: str
    page: int | None
    url: str
    snippet: str
    content: str
    cosine_similarity: float | None = None
    rrf_score: float = 0.0
    applies_to: str | None = None
    academic_year: str | None = None

    def to_client_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "title": self.title,
            "page": self.page,
            "url": self.url,
            "snippet": self.snippet,
        }


@dataclass(frozen=True)
class RetrievalResult:
    sources: list[SourceItem]
    db_available: bool
    used_vector_search: bool
    elapsed_ms: float


def build_source_url(official_url: str, page: int | None) -> str:
    if page is not None and page > 0:
        return f"{official_url}#page={page}"
    return official_url


def make_snippet(content: str, max_chars: int = 240) -> str:
    stripped = re.sub(r"^\[[^\]]+\]\s*", "", content).strip()
    if len(stripped) <= max_chars:
        return stripped
    return stripped[: max_chars - 3].rstrip() + "..."


def format_sources_block(sources: list[SourceItem]) -> str:
    blocks: list[str] = []
    for src in sources:
        meta_parts: list[str] = [src.title]
        if src.applies_to and src.applies_to.lower() not in ("all", "unconfirmed"):
            meta_parts.append(f"applies to: {src.applies_to}")
        if src.academic_year and src.academic_year.lower() != "current":
            meta_parts.append(src.academic_year)
        meta_parts.append(f"page {src.page}" if src.page is not None else "webpage")
        blocks.append(f"[{src.id}] ({', '.join(meta_parts)})\n{src.content}")
    return "\n\n---\n\n".join(blocks)


def parse_citation_markers(
    answer_text: str,
    supplied_sources: list[SourceItem],
) -> tuple[str, list[SourceItem]]:
    """Keep only supplied [S#] markers and return deduplicated cited sources in order."""
    by_id = {s.id: s for s in supplied_sources}
    seen: set[str] = set()
    cited: list[SourceItem] = []

    def _replace(match: re.Match[str]) -> str:
        inner = match.group(1)
        kept: list[str] = []
        for raw_id in inner.split(","):
            sid = raw_id.strip()
            src = by_id.get(sid)
            if src is None:
                continue
            if sid not in seen:
                seen.add(sid)
                cited.append(src)
            kept.append(f"[{sid}]")
        return " ".join(kept)

    cleaned = _MARKER_GROUP_RE.sub(_replace, normalize_model_text(answer_text))
    cleaned = re.sub(r"\s+([.,;!?])", r"\1", cleaned)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned).strip()
    return cleaned, cited


_TITLE_MARKER_RE = re.compile(r"\[\s*([^\[\]\d]{2,60}?)\s*\]")


def normalize_title_citation_markers(
    text: str, supplied_sources: list[SourceItem]
) -> str:
    """Map title-shaped brackets like [UG Manual] back to their [S#] marker.

    The model sometimes expands markers into document names (observed live
    19 Dec 2026: "[UG Manual] IIT Bhilai awards medals…"), which the strict
    [S#] parser drops — answer spoken, zero source cards. Only bracketed
    text matching a supplied source title (case-insensitive, punctuation-
    tolerant) is rewritten; everything else is untouched.
    """
    by_title: dict[str, str] = {}
    for src in supplied_sources:
        key = re.sub(r"[^a-z0-9 ]", "", src.title.lower()).strip()
        if key:
            by_title[key] = src.id

    def _repl(match: re.Match[str]) -> str:
        inner = match.group(1)
        if re.search(r"\d", inner):
            return match.group(0)
        key = re.sub(r"[^a-z0-9 ]", "", inner.lower()).strip()
        sid = by_title.get(key)
        if sid is None and len(key) >= 4:
            # "[Students' Handbook]" for source title "Students' Handbook
            # (July 2023)": unique title-prefix match.
            prefix_matches = [v for t, v in by_title.items() if t.startswith(key)]
            if len(prefix_matches) == 1:
                sid = prefix_matches[0]
        return f"[{sid}]" if sid else match.group(0)

    return _TITLE_MARKER_RE.sub(_repl, text)


_CATALOGUE_CODE_RE = re.compile(r"\[.*?\|\s*([A-Z]{2,4}\d{3})\b")


def catalogue_sources_mentioned(
    answer_text: str, supplied_sources: list[SourceItem]
) -> list[SourceItem]:
    """Catalogue rows whose course code the answer actually quotes.

    Structured-catalogue facts are code-verified at ingest, so when the
    answer names the code (e.g. "CSL202 … 4 credits") the citation can be
    attached by code even if the LLM omitted its [S#] marker — the exact
    omission seen live 19 Dec 2026 on credit answers. Scoped to catalogue
    rows only ("Course catalogue row" in content): chunk sources merely
    mentioning a code (e.g. as a prerequisite) must not be auto-cited.
    """
    text = normalize_model_text(answer_text)
    mentioned: list[SourceItem] = []
    for src in supplied_sources:
        if "Course catalogue row" not in src.content:
            continue
        match = _CATALOGUE_CODE_RE.search(src.content) or _CATALOGUE_CODE_RE.search(src.snippet)
        if match and re.search(rf"\b{re.escape(match.group(1))}\b", text):
            mentioned.append(src)
    return mentioned


_NUMBER_TOKEN_RE = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?")


def unsupported_numbers(answer_text: str, cited: list[SourceItem]) -> list[str]:
    """Numbers/dates in the answer that appear in none of the cited sources.

    Provenance check recorded per turn (not a speech blocker: voice audio
    streams before the full reply exists). A number can be supported yet
    belong to the wrong course — that class is handled by the structured
    course catalogue, not by this check.
    """
    if not cited:
        return []
    haystacks = [normalize_model_text(s.content).lower() for s in cited]
    cleaned = _MARKER_GROUP_RE.sub("", normalize_model_text(answer_text)).lower()
    unsupported: list[str] = []
    for token in _NUMBER_TOKEN_RE.findall(cleaned):
        value = token.replace(",", "")
        normalized = str(int(float(value))) if re.fullmatch(r"\d+\.0+", value) else value
        variants = {token, value, normalized}
        if not any(
            variant in haystack or variant.replace(".", "") in haystack.replace(".", "")
            for haystack in haystacks
            for variant in variants
        ):
            if token not in unsupported:
                unsupported.append(token)
    return unsupported


def strip_citation_markers_for_speech(text: str) -> str:
    """Remove [S1]..[S9] markers (including spaced/grouped variants) before TTS."""
    cleaned = _MARKER_GROUP_RE.sub("", normalize_model_text(text))
    cleaned = re.sub(r"\s+([.,;!?])", r"\1", cleaned)
    cleaned = re.sub(r"\s{2,}", " ", cleaned)
    return cleaned


def is_refusal_or_clarification(text: str) -> bool:
    lower = text.lower()
    return any(
        phrase in lower
        for phrase in (
            "could not find",
            "couldn't find",
            "not found in",
            "do not have",
            "don't have",
            "can't look that up",
            "cannot look that up",
            "admission batch",
            "academic year",
            "which batch",
            "help request",
            "academic office",
            "unofficial ai",
            "cite sources",
            "how can i help",
        )
    )


# Embeddings run on Cloudflare Workers AI (free daily neuron allocation);
# Gemini embeddings were retired 18 Dec 2026 after free-tier quota (HTTP 429)
# burned by repeated eval runs. Output is 768-dim, matching vector(768).
CLOUDFLARE_EMBEDDING_MODEL = "@cf/baai/bge-base-en-v1.5"
# bge pooling must match ingest exactly (cls vs mean spaces are incompatible);
# Cloudflare recommends cls for larger inputs.
EMBEDDING_POOLING = "cls"


def _resolve_embedding_model(model: str | None = None) -> str:
    """Env/DB config may still name the old Gemini model; never send it to Cloudflare."""
    env_model = os.getenv("EMBEDDING_MODEL", "").strip()
    for candidate in (env_model, model or ""):
        candidate = candidate.strip()
        if candidate.startswith("@cf/"):
            return candidate
    return CLOUDFLARE_EMBEDDING_MODEL


async def embed_query_async(
    query_text: str,
    *,
    http_session: aiohttp.ClientSession | None = None,
    api_key: str | None = None,
    model: str | None = None,
    dim: int = 768,
    timeout_s: float = 3.5,
) -> list[float] | None:
    # api_key kept for call-site compatibility; when passed it is the
    # Cloudflare API token, otherwise CLOUDFLARE_API_TOKEN env is used.
    # Optional backup account (CLOUDFLARE_ACCOUNT_ID_BACKUP /
    # CLOUDFLARE_API_TOKEN_BACKUP) is tried once when the primary returns
    # HTTP 429 (daily neuron quota exhausted); same model/pooling, so the
    # vector space is unchanged. No backup vars -> primary-only behavior.
    if not query_text.strip():
        return None
    account_id = os.getenv("CLOUDFLARE_ACCOUNT_ID", "").strip()
    token = (api_key if api_key is not None else os.getenv("CLOUDFLARE_API_TOKEN", "")).strip()
    if not account_id or not token:
        return None

    credentials: list[tuple[str, str]] = [(account_id, token)]
    backup_account = os.getenv("CLOUDFLARE_ACCOUNT_ID_BACKUP", "").strip()
    backup_token = os.getenv("CLOUDFLARE_API_TOKEN_BACKUP", "").strip()
    if backup_account and backup_token and backup_account != account_id:
        credentials.append((backup_account, backup_token))

    resolved_model = _resolve_embedding_model(model)
    payload: dict[str, Any] = {"text": [query_text], "pooling": EMBEDDING_POOLING}
    session = (
        http_session
        if http_session is not None and not http_session.closed
        else _get_embed_session()
    )
    for cred_idx, (acct, tok) in enumerate(credentials):
        url = f"https://api.cloudflare.com/client/v4/accounts/{acct}/ai/run/{resolved_model}"
        headers = {"Authorization": f"Bearer {tok}"}
        try:
            async with session.post(
                url,
                json=payload,
                headers=headers or None,
                timeout=aiohttp.ClientTimeout(total=timeout_s),
            ) as resp:
                if resp.status == 429 and cred_idx + 1 < len(credentials):
                    logger.warning(
                        "Cloudflare query embedding HTTP 429 (quota); trying backup account"
                    )
                    continue
                if resp.status != 200:
                    logger.warning(
                        "Cloudflare query embedding failed with HTTP %s", resp.status
                    )
                    return None
                data = await resp.json()
                if data.get("success") is False:
                    logger.warning("Cloudflare query embedding returned success=false")
                    return None
                rows = (data.get("result") or {}).get("data")
                values = rows[0] if isinstance(rows, list) and rows else None
                if isinstance(values, list) and len(values) == dim:
                    return [float(v) for v in values]
                logger.warning("Cloudflare query embedding returned malformed values")
                return None
        except Exception as exc:  # noqa: BLE001
            logger.warning("Cloudflare query embedding failed, falling back to FTS: %s", exc)
            return None
    return None
    # Shared/caller sessions are intentionally never closed here.


_embed_session: aiohttp.ClientSession | None = None
_embed_session_loop: asyncio.AbstractEventLoop | None = None


def _get_embed_session() -> aiohttp.ClientSession:
    """Process-wide embedding HTTP session (avoids a TLS handshake per turn).

    Keyed by event loop: a session bound to a closed/different loop is replaced.
    """
    global _embed_session, _embed_session_loop
    loop = asyncio.get_running_loop()
    if (
        _embed_session is None
        or _embed_session.closed
        or _embed_session_loop is not loop
    ):
        _embed_session = aiohttp.ClientSession()
        _embed_session_loop = loop
    return _embed_session


# Dual-gate FTS floor (measured 18 Dec 2026 over live search_chunks ranks):
# real/terminology queries score fts_rank 0.009-0.011 (calendar vacation rows)
# while unanswerable queries top out ~0.005 (hostel rent, Wi-Fi password).
# Cosine alone discards abstract terminology questions ("what are vacations
# called") whose embedding is weak against table chunks despite strong FTS.
# Under bge-base-en-v1.5 (golden 52q re-measurement, same day) FTS separation
# holds (unanswerable max 0.0074) and the cosine floor rose 0.35 -> 0.62.
MIN_FTS_RANK_FALLBACK = 0.008


def _resolve_fts_rank_floor(value: float | None = None) -> float:
    """Explicit arg wins, then MIN_FTS_RANK_FALLBACK env, then the measured default.

    Invalid env config must never widen/narrow the gate silently in prod.
    """
    raw: object = value if value is not None else os.getenv("MIN_FTS_RANK_FALLBACK", "")
    try:
        parsed = float(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return MIN_FTS_RANK_FALLBACK
    return parsed if math.isfinite(parsed) and parsed >= 0 else MIN_FTS_RANK_FALLBACK


def _passes_retrieval_gate(
    rows: Any,
    *,
    min_cosine_similarity: float,
    min_fts_rank_fallback: float = MIN_FTS_RANK_FALLBACK,
) -> bool:
    """Keep rows when either signal is strong: best cosine OR best FTS rank."""
    best_cos = max((float(r[10]) for r in rows if r[10] is not None), default=-1.0)
    if best_cos >= min_cosine_similarity:
        return True
    best_fts = max((float(r[11]) for r in rows if r[11] is not None), default=0.0)
    return best_fts >= min_fts_rank_fallback


async def retrieve_sources(
    query_text: str,
    *,
    batch: str | None = None,
    dsn: str | None = None,
    top_k: int = 3,
    candidate_k: int = 20,
    min_cosine_similarity: float = 0.62,
    min_fts_rank_fallback: float | None = None,
    embedding_model: str = CLOUDFLARE_EMBEDDING_MODEL,
    embedding_dim: int = 768,
    http_session: aiohttp.ClientSession | None = None,
) -> RetrievalResult:
    """Run hybrid pgvector + Postgres FTS search via shared search_chunks() SQL function."""
    started = time.perf_counter()
    resolved_dsn = (dsn if dsn is not None else os.getenv("DATABASE_URL", "")).strip()
    if not resolved_dsn:
        return RetrievalResult(
            sources=[],
            db_available=False,
            used_vector_search=False,
            elapsed_ms=(time.perf_counter() - started) * 1000.0,
        )

    query_text = expand_search_synonyms(query_text)

    vector = await embed_query_async(
        query_text,
        http_session=http_session,
        model=embedding_model,
        dim=embedding_dim,
    )
    vec_literal = "[" + ",".join(f"{v:.8f}" for v in vector) + "]" if vector else None

    try:
        async with await open_async_pg(resolved_dsn) as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "select * from search_chunks(%s, %s::vector, %s, %s, %s)",
                    (query_text, vec_literal, batch, top_k, candidate_k),
                )
                rows = await cur.fetchall()
    except Exception as exc:  # noqa: BLE001
        logger.warning("Postgres retrieval unavailable: %s", exc)
        return RetrievalResult(
            sources=[],
            db_available=False,
            used_vector_search=vector is not None,
            elapsed_ms=(time.perf_counter() - started) * 1000.0,
        )

    if not rows:
        return RetrievalResult(
            sources=[],
            db_available=True,
            used_vector_search=vector is not None,
            elapsed_ms=(time.perf_counter() - started) * 1000.0,
        )

    if vector is not None and not _passes_retrieval_gate(
        rows,
        min_cosine_similarity=min_cosine_similarity,
        min_fts_rank_fallback=_resolve_fts_rank_floor(min_fts_rank_fallback),
    ):
        return RetrievalResult(
            sources=[],
            db_available=True,
            used_vector_search=True,
            elapsed_ms=(time.perf_counter() - started) * 1000.0,
        )

    sources: list[SourceItem] = []
    for idx, row in enumerate(rows, start=1):
        title = str(row[2])
        official_url = str(row[3])
        applies_to = str(row[5]) if row[5] is not None else None
        academic_year = str(row[6]) if row[6] is not None else None
        page = int(row[7]) if row[7] is not None else None
        content = str(row[9])
        cos_sim = float(row[10]) if row[10] is not None else None
        rrf_score = float(row[12]) if row[12] is not None else 0.0
        sources.append(
            SourceItem(
                id=f"S{idx}",
                title=title,
                page=page,
                url=build_source_url(official_url, page),
                snippet=make_snippet(content),
                content=content,
                cosine_similarity=cos_sim,
                rrf_score=rrf_score,
                applies_to=applies_to,
                academic_year=academic_year,
            )
        )

    return RetrievalResult(
        sources=sources,
        db_available=True,
        used_vector_search=vector is not None,
        elapsed_ms=(time.perf_counter() - started) * 1000.0,
    )
