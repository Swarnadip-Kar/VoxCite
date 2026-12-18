import { NextResponse } from "next/server";
import { isAdminAuthenticated } from "@/lib/auth-server";
import { getPool, hasDatabaseUrl } from "@/lib/db";
import { AGENT_CACHE_PREFIX, hasRedisConfig, redisCommand } from "@/lib/redis";

const SLUG_PATTERN = /^[a-zA-Z0-9_-]{1,64}$/;
const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export async function PUT(
  request: Request,
  { params }: { params: Promise<{ slug: string }> },
) {
  if (!(await isAdminAuthenticated())) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }
  if (!hasDatabaseUrl()) {
    return NextResponse.json({ error: "DATABASE_URL not configured." }, { status: 503 });
  }

  const { slug } = await params;
  if (!SLUG_PATTERN.test(slug)) {
    return NextResponse.json({ error: "Invalid slug." }, { status: 400 });
  }

  let body: { agentId?: string } = {};
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ error: "Invalid JSON body." }, { status: 400 });
  }

  const agentId = (body.agentId ?? "").trim();
  if (!UUID_RE.test(agentId)) {
    return NextResponse.json({ error: "Valid agentId UUID is required." }, { status: 400 });
  }

  const pool = getPool();
  const agentCheck = await pool.query("select id from agents where id = $1", [agentId]);
  if (agentCheck.rows.length === 0) {
    return NextResponse.json({ error: "Agent not found." }, { status: 404 });
  }

  await pool.query(
    `
    insert into web_endpoints (slug, agent_id)
    values ($1, $2)
    on conflict (slug) do update set agent_id = excluded.agent_id
    `,
    [slug, agentId],
  );

  if (hasRedisConfig()) {
    await Promise.all([
      redisCommand(["DEL", `${AGENT_CACHE_PREFIX}${slug}`]).catch(() => undefined),
      redisCommand(["DEL", `vox:endpoint:${slug}`]).catch(() => undefined),
    ]);
  }

  return NextResponse.json({ slug, agentId });
}
