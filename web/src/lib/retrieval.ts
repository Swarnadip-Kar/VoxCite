import { getPool, hasDatabaseUrl } from "./db";
import { embedQuery } from "./embeddings";
import { buildSourceUrl, SourceItem } from "./citations";
import { passesRetrievalGate, resolveMinFtsRankFallback } from "./retrievalGate";
import { expandSearchSynonyms } from "./searchSynonyms";
import {
  courseSourceContent,
  matchCourses,
  parseCourseQuery,
  type CourseRow,
} from "./courses";

interface CourseDbRow {
  code: string;
  title: string;
  credits: string | number;
  ltp: string;
  page: number | null;
  doc_title: string;
  official_url: string;
}

// DB fetch for the structured course catalogue (courses.ts stays pure for
// node:test). Fails soft to [] until migration 012 is applied and Courses
// of Study is re-ingested.
async function lookupCourseSources(queryText: string): Promise<RetrievedSource[]> {
  const { code, tokens: queryTokens } = parseCourseQuery(queryText);
  if (!code && queryTokens.size === 0) return [];
  try {
    const pool = getPool();
    const res = await pool.query<CourseDbRow>(
      `select c.code, c.title, c.credits, c.ltp, c.page, d.title as doc_title, d.official_url
       from courses c
       join documents d on d.id = c.document_id and d.status = 'active'`,
    );
    const rows: CourseRow[] = res.rows.map((r) => ({
      code: r.code,
      title: r.title,
      credits: Number(r.credits),
      ltp: r.ltp,
      page: r.page,
      docTitle: r.doc_title,
      officialUrl: r.official_url,
    }));
    return matchCourses(rows, queryText).map((course, idx) => {
      const content = courseSourceContent(course);
      return {
        id: `S${idx + 1}`,
        title: course.docTitle,
        page: course.page,
        url: buildSourceUrl(course.officialUrl, course.page),
        snippet: content,
        content,
        cosineSimilarity: null,
        rrfScore: 0,
        appliesTo: null,
        academicYear: null,
      };
    });
  } catch (err) {
    console.error(
      "[courses] catalogue lookup unavailable, continuing without it:",
      err instanceof Error ? err.message : "unknown error",
    );
    return [];
  }
}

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
  // Structured course catalogue (migration 012): code-verified rows are
  // prepended as S1.. and chunk sources renumbered after them. Fails soft
  // to [] before migration/re-ingest.
  const courseSources = await lookupCourseSources(queryText);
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
      return { sources: courseSources, dbAvailable: true, usedVectorSearch: vector !== null };
    }

    // Dual gate: weak cosine alone must not discard strong FTS hits
    // (abstract terminology questions embed weakly against table chunks).
    // Skipped when the embedding call failed (e.g. HTTP 429): FTS-only
    // degradation returns whatever FTS found, matching the Python agent.
    if (vector !== null && !passesRetrievalGate(rows, minCosine, minFtsRankFallback)) {
      // Catalogue rows are code-verified and independent of the embedding
      // gate, so they survive a gate failure that discards chunk hits.
      return { sources: courseSources, dbAvailable: true, usedVectorSearch: true };
    }

const chunkSources: RetrievedSource[] = rows.map((row, idx) => ({
      id: `S${courseSources.length + idx + 1}`,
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

    const sources = [...courseSources, ...chunkSources];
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
