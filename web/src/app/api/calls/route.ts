import { NextResponse } from "next/server";
import { isAdminAuthenticated } from "@/lib/auth-server";
import { getPool, hasDatabaseUrl } from "@/lib/db";

function percentile(sorted: number[], p: number): number | null {
  if (sorted.length === 0) return null;
  const idx = Math.min(sorted.length - 1, Math.floor((sorted.length - 1) * p));
  return Math.round(sorted[idx] * 10) / 10;
}

export async function GET() {
  if (!(await isAdminAuthenticated())) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }
  if (!hasDatabaseUrl()) {
    return NextResponse.json({ error: "DATABASE_URL not configured." }, { status: 503 });
  }

  const pool = getPool();
  const [callsRes, latencyRes, docsRes, helpRes] = await Promise.all([
    pool.query(
      `
      select
        c.id,
        c.channel,
        c.room_name,
        c.status,
        c.started_at,
        c.ended_at,
        c.end_reason,
        av.version as agent_version,
        a.name as agent_name,
        (select count(*)::int from call_turns ct where ct.call_id = c.id) as turn_count
      from calls c
      join agent_versions av on av.id = c.agent_version_id
      join agents a on a.id = av.agent_id
      order by c.started_at desc
      limit 50
      `,
    ),
    pool.query<{ latency: Record<string, number> | null }>(
      `
      select latency
      from call_turns
      where speaker = 'agent' and latency is not null
      order by created_at desc
      limit 200
      `,
    ),
    pool.query(
      `
      select
        d.id,
        d.title,
        d.official_url,
        d.applies_to,
        d.academic_year,
        d.doc_type,
        d.status,
        d.fetched_at,
        (select count(*)::int from chunks c where c.document_id = d.id) as chunk_count
      from documents d
      order by d.status asc, d.fetched_at desc
      limit 50
      `,
    ),
    pool.query(
      `
      select id, call_id, question, contact_email, status, created_at
      from help_requests
      order by created_at desc
      limit 50
      `,
    ),
  ]);

  const e2eValues = latencyRes.rows
    .map((r) => r.latency?.e2e_ms)
    .filter((v): v is number => typeof v === "number" && Number.isFinite(v))
    .sort((a, b) => a - b);

  const retrievalValues = latencyRes.rows
    .map((r) => r.latency?.retrieval_ms)
    .filter((v): v is number => typeof v === "number" && Number.isFinite(v))
    .sort((a, b) => a - b);

  const llmTtftValues = latencyRes.rows
    .map((r) => r.latency?.llm_ttft_ms)
    .filter((v): v is number => typeof v === "number" && Number.isFinite(v))
    .sort((a, b) => a - b);

  const ttsTtfbValues = latencyRes.rows
    .map((r) => r.latency?.tts_ttfb_ms)
    .filter((v): v is number => typeof v === "number" && Number.isFinite(v))
    .sort((a, b) => a - b);

  return NextResponse.json({
    calls: callsRes.rows,
    documents: docsRes.rows,
    helpRequests: helpRes.rows,
    latencySummary: {
      sampleCount: e2eValues.length,
      e2eP50Ms: percentile(e2eValues, 0.5),
      e2eP95Ms: percentile(e2eValues, 0.95),
      retrievalP50Ms: percentile(retrievalValues, 0.5),
      llmTtftP50Ms: percentile(llmTtftValues, 0.5),
      ttsTtfbP50Ms: percentile(ttsTtfbValues, 0.5),
      recentE2eMs: latencyRes.rows
        .map((r) => r.latency?.e2e_ms)
        .filter((v): v is number => typeof v === "number")
        .slice(0, 30)
        .reverse(),
    },
  });
}
