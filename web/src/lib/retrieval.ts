import { getPool, hasDatabaseUrl } from "./db";
import { embedQuery } from "./embeddings";
import { buildSourceUrl, SourceItem } from "./citations";
import { passesRetrievalGate, resolveMinFtsRankFallback } from "./retrievalGate";
import { expandSearchSynonyms } from "./searchSynonyms";

export interface RetrievedSource extends SourceItem {
  content: string;
  cosineSimilarity: number | null;
  rrfScore: number;
  appliesTo?: string | null;
  academicYear?: string | null;
}

export interface RetrievalOutcome {
  sources: RetrievedSource[];
  dbAvailable: boolean;
  usedVectorSearch: boolean;
}

interface SearchChunkRow {
  chunk_id: string;
  document_id: string;
  title: string;
  official_url: string;
  doc_type: string | null;
  applies_to: string | null;
  academic_year: string | null;
  page: number | null;
  heading: string | null;
  content: string;
  cosine_similarity: number | null;
  fts_rank: number | null;
  rrf_score: number;
}

function makeSnippet(content: string): string {
  const withoutPrefix = content.replace(/^\[[^\]]+\]\s*/, "").trim();
  if (withoutPrefix.length <= 240) {
    return withoutPrefix;
  }
  return `${withoutPrefix.slice(0, 237).trimEnd()}...`;
}

export async function retrieveSources(
  queryText: string,
  batch?: string | null,
): Promise<RetrievalOutcome> {
  if (!hasDatabaseUrl()) {
    return { sources: [], dbAvailable: false, usedVectorSearch: false };
  }

  const parsedTopK = Number.parseInt(process.env.RETRIEVAL_TOP_K || "3", 10);
  const topK = parsedTopK > 0 ? parsedTopK : 3;
  const parsedCandidateK = Number.parseInt(process.env.RETRIEVAL_CANDIDATE_K || "20", 10);
  const candidateK = parsedCandidateK > 0 ? parsedCandidateK : 20;
  const parsedMinCosine = Number.parseFloat(process.env.MIN_COSINE_SIMILARITY || "0.62");
  const minCosine = Number.isFinite(parsedMinCosine) ? parsedMinCosine : 0.62;
  const minFtsRankFallback = resolveMinFtsRankFallback(process.env.MIN_FTS_RANK_FALLBACK);

  const expandedQuery = expandSearchSynonyms(queryText);
  const vector = await embedQuery(expandedQuery);
  const vectorParam = vector ? `[${vector.join(",")}]` : null;

  try {
    const pool = getPool();
    const res = await pool.query<SearchChunkRow>(
      "select * from search_chunks($1, $2::vector, $3, $4, $5)",
      [expandedQuery, vectorParam, batch?.trim() || null, topK, candidateK],
    );

    const rows = res.rows;
    if (rows.length === 0) {
      return { sources: [], dbAvailable: true, usedVectorSearch: vector !== null };
    }

    // Dual gate: weak cosine alone must not discard strong FTS hits
    // (abstract terminology questions embed weakly against table chunks).
    // Skipped when the embedding call failed (e.g. HTTP 429): FTS-only
    // degradation returns whatever FTS found, matching the Python agent.
    if (vector !== null && !passesRetrievalGate(rows, minCosine, minFtsRankFallback)) {
      return { sources: [], dbAvailable: true, usedVectorSearch: true };
    }

const sources: RetrievedSource[] = rows.map((row, idx) => ({
      id: `S${idx + 1}`,
      title: row.title,
      page: row.page,
      url: buildSourceUrl(row.official_url, row.page),
      snippet: makeSnippet(row.content),
      content: row.content,
      cosineSimilarity: row.cosine_similarity,
      rrfScore: row.rrf_score,
      appliesTo: row.applies_to,
      academicYear: row.academic_year,
    }));

    return {
      sources,
      dbAvailable: true,
      usedVectorSearch: vector !== null,
    };
  } catch (err) {
    // Message only: pg errors must not leak connection details into logs.
    console.error(
      "[retrieval] search_chunks failed, returning dbAvailable=false:",
      err instanceof Error ? err.message : "unknown error",
    );
    return { sources: [], dbAvailable: false, usedVectorSearch: vector !== null };
  }
}

export function formatSourcesPromptBlock(sources: RetrievedSource[]): string {
  return sources
    .map((s) => {
      const meta: string[] = [s.title];
      if (s.appliesTo && !["all", "unconfirmed"].includes(s.appliesTo.toLowerCase())) {
        meta.push(`applies to: ${s.appliesTo}`);
      }
      if (s.academicYear && s.academicYear.toLowerCase() !== "current") {
        meta.push(s.academicYear);
      }
      meta.push(s.page !== null ? `page ${s.page}` : "webpage");
      return `[${s.id}] (${meta.join(", ")})\n${s.content}`;
    })
    .join("\n\n---\n\n");
}
