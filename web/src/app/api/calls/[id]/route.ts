import { NextResponse } from "next/server";
import { isAdminAuthenticated } from "@/lib/auth-server";
import { getPool, hasDatabaseUrl } from "@/lib/db";

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export async function GET(
  _request: Request,
  { params }: { params: Promise<{ id: string }> },
) {
  if (!(await isAdminAuthenticated())) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }
  if (!hasDatabaseUrl()) {
    return NextResponse.json({ error: "DATABASE_URL not configured." }, { status: 503 });
  }

  const { id } = await params;
  if (!UUID_RE.test(id)) {
    return NextResponse.json({ error: "Invalid call id." }, { status: 400 });
  }

  const pool = getPool();
  const [callRes, turnsRes] = await Promise.all([
    pool.query(
      `
      select c.*, av.version as agent_version, a.name as agent_name
      from calls c
      join agent_versions av on av.id = c.agent_version_id
      join agents a on a.id = av.agent_id
      where c.id = $1
      `,
      [id],
    ),
    pool.query(
      `
      select id, seq, speaker, transcript, citations, latency, interrupted, created_at
      from call_turns
      where call_id = $1
      order by seq asc
      `,
      [id],
    ),
  ]);

  if (callRes.rows.length === 0) {
    return NextResponse.json({ error: "Call not found." }, { status: 404 });
  }

  return NextResponse.json({
    call: callRes.rows[0],
    turns: turnsRes.rows,
  });
}
