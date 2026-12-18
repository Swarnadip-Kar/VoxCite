import { NextResponse } from "next/server";
import { isAdminAuthenticated } from "@/lib/auth-server";
import { getPool, hasDatabaseUrl } from "@/lib/db";
import { AGENT_CACHE_PREFIX, hasRedisConfig, redisCommand } from "@/lib/redis";

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

async function invalidateAgentSlugCaches(slugs: string[]) {
  if (!hasRedisConfig() || slugs.length === 0) return;
  await Promise.all(
    slugs.map((slug) =>
      redisCommand(["DEL", `${AGENT_CACHE_PREFIX}${slug}`]).catch(() => undefined),
    ),
  );
}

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
    return NextResponse.json({ error: "Invalid agent id." }, { status: 400 });
  }

  const pool = getPool();
  const agentRes = await pool.query(
    `select id, name, active_version_id from agents where id = $1`,
    [id],
  );
  if (agentRes.rows.length === 0) {
    return NextResponse.json({ error: "Agent not found." }, { status: 404 });
  }

  const versionsRes = await pool.query(
    `
    select id, version, system_prompt, model_config, tool_config, retrieval_config, created_at
    from agent_versions
    where agent_id = $1
    order by version desc
    limit 20
    `,
    [id],
  );

  return NextResponse.json({
    agent: agentRes.rows[0],
    versions: versionsRes.rows,
  });
}

export async function PATCH(
  request: Request,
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
    return NextResponse.json({ error: "Invalid agent id." }, { status: 400 });
  }

  let body: {
    systemPrompt?: string;
    modelConfig?: Record<string, unknown>;
    toolConfig?: Record<string, unknown>;
    retrievalConfig?: Record<string, unknown>;
  } = {};
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ error: "Invalid JSON body." }, { status: 400 });
  }

  const pool = getPool();
  const client = await pool.connect();

  try {
    await client.query("begin");
    const currentRes = await client.query<{
      version: number;
      system_prompt: string;
      model_config: Record<string, unknown>;
      tool_config: Record<string, unknown>;
      retrieval_config: Record<string, unknown>;
    }>(
      `
      select av.version, av.system_prompt, av.model_config, av.tool_config, av.retrieval_config
      from agents a
      join agent_versions av on av.id = a.active_version_id
      where a.id = $1
      `,
      [id],
    );

    if (currentRes.rows.length === 0) {
      await client.query("rollback");
      return NextResponse.json({ error: "Agent not found." }, { status: 404 });
    }

    const curr = currentRes.rows[0];
    const maxVerRes = await client.query<{ max_ver: number }>(
      "select coalesce(max(version), 0)::int as max_ver from agent_versions where agent_id = $1",
      [id],
    );
    const nextVersion = (maxVerRes.rows[0]?.max_ver ?? curr.version) + 1;
    const newVersionId = crypto.randomUUID();

    const nextPrompt = (body.systemPrompt ?? curr.system_prompt).trim();
    const nextModel = body.modelConfig ?? curr.model_config;
    const nextTool = body.toolConfig ?? curr.tool_config;
    const nextRetrieval = body.retrievalConfig ?? curr.retrieval_config;

    await client.query(
      `
      insert into agent_versions (
        id, agent_id, version, system_prompt, model_config, tool_config, retrieval_config
      ) values ($1, $2, $3, $4, $5::jsonb, $6::jsonb, $7::jsonb)
      `,
      [
        newVersionId,
        id,
        nextVersion,
        nextPrompt,
        JSON.stringify(nextModel),
        JSON.stringify(nextTool),
        JSON.stringify(nextRetrieval),
      ],
    );

    await client.query(
      "update agents set active_version_id = $1 where id = $2",
      [newVersionId, id],
    );

    const slugRes = await client.query<{ slug: string }>(
      "select slug from web_endpoints where agent_id = $1",
      [id],
    );
    await client.query("commit");

    await invalidateAgentSlugCaches(slugRes.rows.map((r) => r.slug));

    return NextResponse.json({
      agentId: id,
      active_version_id: newVersionId,
      version: nextVersion,
    });
  } catch (err) {
    await client.query("rollback");
    return NextResponse.json(
      { error: err instanceof Error ? err.message : "Failed to publish new agent version." },
      { status: 500 },
    );
  } finally {
    client.release();
  }
}
