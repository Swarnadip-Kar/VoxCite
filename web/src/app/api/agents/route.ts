import { NextResponse } from "next/server";
import { isAdminAuthenticated } from "@/lib/auth-server";
import { getPool, hasDatabaseUrl } from "@/lib/db";

const DEFAULT_BUSINESS_ID = "00000000-0000-0000-0000-000000000001";

export async function GET() {
  if (!(await isAdminAuthenticated())) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }
  if (!hasDatabaseUrl()) {
    return NextResponse.json({ error: "DATABASE_URL not configured." }, { status: 503 });
  }

  const pool = getPool();
  const res = await pool.query(
    `
    select
      a.id,
      a.name,
      a.active_version_id,
      av.version,
      av.system_prompt,
      av.model_config,
      av.tool_config,
      av.retrieval_config,
      av.created_at,
      coalesce(
        (select array_agg(we.slug order by we.slug) from web_endpoints we where we.agent_id = a.id),
        '{}'::text[]
      ) as slugs
    from agents a
    left join agent_versions av on av.id = a.active_version_id
    order by a.name asc
    `,
  );

  return NextResponse.json({ agents: res.rows });
}

export async function POST(request: Request) {
  if (!(await isAdminAuthenticated())) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }
  if (!hasDatabaseUrl()) {
    return NextResponse.json({ error: "DATABASE_URL not configured." }, { status: 503 });
  }

  let body: {
    name?: string;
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

  const name = (body.name ?? "").trim();
  const systemPrompt = (body.systemPrompt ?? "").trim();
  if (!name || !systemPrompt) {
    return NextResponse.json(
      { error: "name and systemPrompt are required." },
      { status: 400 },
    );
  }

  const agentId = crypto.randomUUID();
  const versionId = crypto.randomUUID();
  const modelConfig = body.modelConfig ?? {
    stt_model: "nova-3",
    stt_language: "multi",
    tts_model: "aura-2-thalia-en",
    llm_primary: "openai/gpt-oss-120b",
    llm_fallback: "openai/gpt-oss-20b",
    reasoning_effort: "low",
  };
  const toolConfig = body.toolConfig ?? { create_help_request: { enabled: true } };
  const retrievalConfig = body.retrievalConfig ?? {
    top_k: 3,
    candidate_k: 20,
    min_cosine_similarity: 0.62,
    embedding_model: "@cf/baai/bge-base-en-v1.5",
    embedding_dim: 768,
  };

  const pool = getPool();
  const client = await pool.connect();
  try {
    await client.query("begin");
    await client.query(
      "insert into agents (id, business_id, name) values ($1, $2, $3)",
      [agentId, DEFAULT_BUSINESS_ID, name],
    );
    await client.query(
      `insert into agent_versions (
        id, agent_id, version, system_prompt, model_config, tool_config, retrieval_config
      ) values ($1, $2, 1, $3, $4::jsonb, $5::jsonb, $6::jsonb)`,
      [
        versionId,
        agentId,
        systemPrompt,
        JSON.stringify(modelConfig),
        JSON.stringify(toolConfig),
        JSON.stringify(retrievalConfig),
      ],
    );
    await client.query(
      "update agents set active_version_id = $1 where id = $2",
      [versionId, agentId],
    );
    await client.query("commit");
  } catch (err) {
    await client.query("rollback");
    return NextResponse.json(
      { error: err instanceof Error ? err.message : "Failed to create agent." },
      { status: 500 },
    );
  } finally {
    client.release();
  }

  return NextResponse.json(
    { id: agentId, name, active_version_id: versionId, version: 1 },
    { status: 201 },
  );
}
