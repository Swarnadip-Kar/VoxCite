import test from "node:test";
import assert from "node:assert/strict";
import { embedQuery } from "./embeddings.ts";
import {
  MIN_FTS_RANK_FALLBACK,
  passesRetrievalGate,
  resolveMinFtsRankFallback,
} from "./retrievalGate.ts";
import { expandSearchSynonyms } from "./searchSynonyms.ts";

test("expandSearchSynonyms bridges colloquial holiday names to document terms", () => {
  // Reported live miss: corpus says "Dussehra / Vijaya Dashmi" inside the
  // Mid-Semester break; users ask for "Puja vacation".
  const expanded = expandSearchSynonyms("when is puja vacation starting for 2026-27");
  assert.match(expanded, /puja vacation/);
  assert.match(expanded, /dussehra/);
  assert.match(expanded, /vijaya dashami/);
  assert.match(expanded, /mid-semester break/);
  assert.doesNotMatch(expanded, /intra-semester/);
  assert.equal(expandSearchSynonyms("hostel mess menu"), "hostel mess menu");
  assert.match(expandSearchSynonyms("minimum cgpa for btech"), /eligible for the award of btech degree/);
  // Terminology miss (eval q52): bare "vacations" must pull in the official
  // calendar/manual terms so the answering chunk outranks per-holiday chunks.
  const vac = expandSearchSynonyms("what are the vacations called in the 2026-27 academic calendar?");
  assert.match(vac, /mid-semester break/);
  assert.match(vac, /inter-semester vacation/);
  const thisYear = expandSearchSynonyms("dates for holidays this year?");
  assert.match(thisYear, /institute holidays complete list/);
  assert.match(thisYear, new RegExp(String(new Date().getFullYear())));
  const leave = expandSearchSynonyms("what is the leave policy?");
  assert.match(leave, /absence from institute/);
});

test("passesRetrievalGate keeps strong FTS hits despite weak cosine", () => {
  // Measured 18 Dec 2026: terminology/real queries score fts_rank ~0.009-0.011
  // with weak cosine against table chunks; unanswerables top out ~0.005.
  assert.equal(MIN_FTS_RANK_FALLBACK, 0.008);
  assert.equal(
    passesRetrievalGate([{ cosine_similarity: 0.2, fts_rank: 0.0105 }], 0.35),
    true,
  );
  assert.equal(
    passesRetrievalGate(
      [
        { cosine_similarity: 0.18, fts_rank: 0.004 },
        { cosine_similarity: 0.31, fts_rank: 0.005 },
      ],
      0.35,
    ),
    false,
  );
  // Strong cosine alone still passes, and both signals may be null (FTS-only rows).
  assert.equal(
    passesRetrievalGate([{ cosine_similarity: 0.52, fts_rank: 0.001 }], 0.35),
    true,
  );
  assert.equal(
    passesRetrievalGate([{ cosine_similarity: null, fts_rank: 0.009 }], 0.35),
    true,
  );
  assert.equal(
    passesRetrievalGate([{ cosine_similarity: null, fts_rank: null }], 0.35),
    false,
  );
  assert.equal(passesRetrievalGate([], 0.35), false);
  // Boundary values clear their floors; pg may also surface numbers as strings.
  assert.equal(
    passesRetrievalGate([{ cosine_similarity: "0.2", fts_rank: "0.008" }], 0.35),
    true,
  );
  assert.equal(
    passesRetrievalGate([{ cosine_similarity: "0.35", fts_rank: null }], 0.35),
    true,
  );
  // Explicit floor overrides the default (prod tuning without code change).
  assert.equal(passesRetrievalGate([{ cosine_similarity: 0.2, fts_rank: 0.009 }], 0.35, 0.012), false);
});

test("resolveMinFtsRankFallback rejects invalid prod config", () => {
  assert.equal(resolveMinFtsRankFallback(undefined), MIN_FTS_RANK_FALLBACK);
  assert.equal(resolveMinFtsRankFallback(""), MIN_FTS_RANK_FALLBACK);
  assert.equal(resolveMinFtsRankFallback("0.01"), 0.01);
  assert.equal(resolveMinFtsRankFallback("garbage"), MIN_FTS_RANK_FALLBACK);
  assert.equal(resolveMinFtsRankFallback("-0.5"), MIN_FTS_RANK_FALLBACK);
  assert.equal(resolveMinFtsRankFallback("Infinity"), MIN_FTS_RANK_FALLBACK);
});

test("embedQuery uses Cloudflare bge and degrades to null on failures", async () => {
  const originalFetch = globalThis.fetch;
  const envKeys = [
    "CLOUDFLARE_ACCOUNT_ID",
    "CLOUDFLARE_API_TOKEN",
    "EMBEDDING_MODEL",
    "EMBEDDING_DIM",
    "GOOGLE_API_KEY",
  ] as const;
  const savedEnv = new Map(envKeys.map((k) => [k, process.env[k]]));
  const warnings: string[] = [];
  const originalWarn = console.warn;
  console.warn = (...args: unknown[]) => {
    warnings.push(args.map(String).join(" "));
  };
  let seenUrl = "";
  let seenInit: RequestInit | undefined;
  const restoreEnv = () => {
    for (const k of envKeys) {
      const v = savedEnv.get(k);
      if (v === undefined) delete process.env[k];
      else process.env[k] = v;
    }
  };
  try {
    process.env.CLOUDFLARE_ACCOUNT_ID = "acct-123";
    process.env.CLOUDFLARE_API_TOKEN = "test-token";
    delete process.env.EMBEDDING_MODEL;
    delete process.env.EMBEDDING_DIM;
    delete process.env.GOOGLE_API_KEY;

    // 429s degrade to null (FTS fallback) and the reason is logged.
    globalThis.fetch = (async (url: string|URL|Request, init?: RequestInit) => {
      seenUrl = String(url);
      seenInit = init;
      return new Response("quota", { status: 429 });
    }) as typeof fetch;
    assert.equal(await embedQuery("what are vacations called"), null);
    assert.match(warnings.join("\n"), /HTTP 429/);
    assert.match(seenUrl, /api\.cloudflare\.com\/client\/v4\/accounts\/acct-123\/ai\/run\/@cf\/baai\/bge-base-en-v1\.5/);
    assert.equal(
      (seenInit?.headers as Record<string, string>)?.Authorization,
      "Bearer test-token",
    );
    assert.match(String(seenInit?.body), /"pooling":"cls"/);

    // Happy path: valid 768-dim embedding passes through.
    const values = Array.from({ length: 768 }, () => 0.01);
    globalThis.fetch = (async () =>
      Response.json({ success: true, result: { data: [values] } })) as typeof fetch;
    assert.deepEqual(await embedQuery("minimum cgpa"), values);

    // Cloudflare-level failure (success=false) degrades instead of throwing.
    globalThis.fetch = (async () =>
      Response.json({ success: false, errors: [{ message: "bad model" }] })) as typeof fetch;
    assert.equal(await embedQuery("minimum cgpa"), null);

    // Malformed embedding (wrong dimensionality) degrades instead of poisoning search.
    globalThis.fetch = (async () =>
      Response.json({ success: true, result: { data: [[0.1, 0.2]] } })) as typeof fetch;
    assert.equal(await embedQuery("minimum cgpa"), null);

    // Network/timeout failures degrade to null rather than throwing into retrieval.
    globalThis.fetch = (async () => {
      throw new Error("socket hang up");
    }) as typeof fetch;
    assert.equal(await embedQuery("minimum cgpa"), null);
  } finally {
    globalThis.fetch = originalFetch;
    console.warn = originalWarn;
    restoreEnv();
  }

  // No Cloudflare credentials (and no Gemini fallback anymore): no fetch
  // attempt, immediate FTS-only degradation.
  delete process.env.CLOUDFLARE_ACCOUNT_ID;
  delete process.env.CLOUDFLARE_API_TOKEN;
  let fetched = false;
  globalThis.fetch = (async () => {
    fetched = true;
    throw new Error("must not be called");
  }) as typeof fetch;
  try {
    assert.equal(await embedQuery("minimum cgpa"), null);
    assert.equal(fetched, false);
  } finally {
    globalThis.fetch = originalFetch;
    restoreEnv();
  }
});

test("embedQuery retries backup account on primary HTTP 429", async () => {
  const originalFetch = globalThis.fetch;
  const envKeys = [
    "CLOUDFLARE_ACCOUNT_ID",
    "CLOUDFLARE_API_TOKEN",
    "CLOUDFLARE_ACCOUNT_ID_BACKUP",
    "CLOUDFLARE_API_TOKEN_BACKUP",
    "EMBEDDING_DIM",
  ] as const;
  const saved = new Map(envKeys.map((k) => [k, process.env[k]]));
  const seenUrls: string[] = [];
  try {
    process.env.CLOUDFLARE_ACCOUNT_ID = "acct-primary";
    process.env.CLOUDFLARE_API_TOKEN = "primary-token";
    process.env.CLOUDFLARE_ACCOUNT_ID_BACKUP = "acct-backup";
    process.env.CLOUDFLARE_API_TOKEN_BACKUP = "backup-token";
    delete process.env.EMBEDDING_DIM;
    const values = Array.from({ length: 768 }, () => 0.01);
    let call = 0;
    globalThis.fetch = (async (url: string | URL) => {
      seenUrls.push(String(url));
      call += 1;
      if (call === 1) return new Response("quota", { status: 429 });
      return Response.json({ success: true, result: { data: [values] } });
    }) as typeof fetch;
    assert.deepEqual(await embedQuery("minimum cgpa"), values);
    assert.match(seenUrls[0], /accounts\/acct-primary\//);
    assert.match(seenUrls[1], /accounts\/acct-backup\//);
  } finally {
    globalThis.fetch = originalFetch;
    for (const k of envKeys) {
      const v = saved.get(k);
      if (v === undefined) delete process.env[k];
      else process.env[k] = v;
    }
  }
});
