// Dual-gate FTS floor (measured 18 Dec 2026 over live search_chunks ranks):
// real/terminology queries score fts_rank 0.009-0.011 (calendar vacation rows)
// while unanswerable queries top out ~0.005 (hostel rent, Wi-Fi password).
// Cosine alone discards abstract terminology questions ("what are vacations
// called") whose embedding is weak against table chunks despite strong FTS.
// Under bge-base-en-v1.5 (golden 52q re-measurement, same day) FTS separation
// holds (unanswerable max 0.0074) and the cosine floor rose 0.35 -> 0.62.
export const MIN_FTS_RANK_FALLBACK = 0.008;

export interface GateRow {
  cosine_similarity?: number | string | null;
  fts_rank?: number | string | null;
}

function toFiniteOrNull(value: number | string | null | undefined): number | null {
  if (value === null || value === undefined) {
    return null;
  }
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
}

/** Invalid env config must never widen/narrow the gate silently in prod. */
export function resolveMinFtsRankFallback(raw: string | undefined): number {
  if (raw === undefined || raw.trim() === "") {
    return MIN_FTS_RANK_FALLBACK;
  }
  const parsed = Number.parseFloat(raw);
  return Number.isFinite(parsed) && parsed >= 0 ? parsed : MIN_FTS_RANK_FALLBACK;
}

/** Keep rows when either signal is strong: best cosine OR best FTS rank. */
export function passesRetrievalGate(
  rows: GateRow[],
  minCosineSimilarity: number,
  minFtsRankFallback: number = MIN_FTS_RANK_FALLBACK,
): boolean {
  let bestCosine = -1;
  let bestFtsRank = 0;
  for (const row of rows) {
    const cosine = toFiniteOrNull(row.cosine_similarity);
    if (cosine !== null && cosine > bestCosine) {
      bestCosine = cosine;
    }
    const ftsRank = toFiniteOrNull(row.fts_rank);
    if (ftsRank !== null && ftsRank > bestFtsRank) {
      bestFtsRank = ftsRank;
    }
  }
  if (bestCosine >= minCosineSimilarity) {
    return true;
  }
  return bestFtsRank >= minFtsRankFallback;
}
