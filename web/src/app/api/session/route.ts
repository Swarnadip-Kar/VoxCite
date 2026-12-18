import { NextResponse } from "next/server";
import { AccessToken } from "livekit-server-sdk";
import { RoomAgentDispatch, RoomConfiguration } from "@livekit/protocol";
import { getPool, hasDatabaseUrl } from "@/lib/db";
import {
  checkRateLimit,
  extractClientIp,
  hasRedisConfig,
  hashClientIp,
  redisCommand,
  releaseVoiceSlot,
  reserveVoiceSlot,
} from "@/lib/redis";

const SLUG_PATTERN = /^[a-zA-Z0-9_-]{1,64}$/;

async function resolveAgentNameForSlug(slug: string, defaultAgentName: string): Promise<string | null> {
  const cacheKey = `vox:endpoint:${slug}`;
  if (hasRedisConfig()) {
    try {
      const cached = await redisCommand<string | null>(["GET", cacheKey]);
      if (cached) return cached;
    } catch {
      // fall through to DB
    }
  }

  if (!hasDatabaseUrl()) {
    return defaultAgentName;
  }

  try {
    const pool = getPool();
    const res = await pool.query<{ name: string }>(
      `select a.name
       from web_endpoints we
       join agents a on a.id = we.agent_id
       where we.slug = $1
       limit 1`,
      [slug],
    );
    if (res.rows.length === 0) {
      return null;
    }
    const agentName = res.rows[0].name || defaultAgentName;
    if (hasRedisConfig()) {
      await redisCommand(["SET", cacheKey, agentName, "EX", 300]).catch(() => undefined);
    }
    return agentName;
  } catch {
    return defaultAgentName;
  }
}

interface SessionRequestBody {
  slug?: string;
}

export async function POST(request: Request) {
  let body: SessionRequestBody = {};
  try {
    body = (await request.json()) as SessionRequestBody;
  } catch {
    body = {};
  }

  const slug = (body.slug ?? "academic").trim() || "academic";
  if (!SLUG_PATTERN.test(slug)) {
    return NextResponse.json(
      { error: "Invalid slug. Use 1-64 alphanumeric, hyphen, or underscore characters." },
      { status: 400 },
    );
  }

  const apiKey = process.env.LIVEKIT_API_KEY;
  const apiSecret = process.env.LIVEKIT_API_SECRET;
  const serverUrl = process.env.LIVEKIT_URL || process.env.NEXT_PUBLIC_LIVEKIT_URL;
  const defaultAgentName = process.env.LIVEKIT_AGENT_NAME || "campus-agent";
  const maxSessions = Math.max(
    1,
    Number.parseInt(process.env.MAX_VOICE_SESSIONS || "4", 10) || 4,
  );

  const resolvedAgentName = await resolveAgentNameForSlug(slug, defaultAgentName);
  if (!resolvedAgentName) {
    return NextResponse.json(
      { error: `Unknown endpoint slug /a/${slug}.`, offerTextChat: true },
      { status: 404 },
    );
  }

  const missing: string[] = [];
  if (!apiKey) missing.push("LIVEKIT_API_KEY");
  if (!apiSecret) missing.push("LIVEKIT_API_SECRET");
  if (!serverUrl) missing.push("LIVEKIT_URL");

  if (missing.length > 0) {
    return NextResponse.json(
      {
        error: `LiveKit server environment variables missing: ${missing.join(", ")}`,
      },
      { status: 500 },
    );
  }

  const clientHash = hashClientIp(extractClientIp(request));
  const callId = crypto.randomUUID();
  let slotReserved = false;

  if (hasRedisConfig()) {
    try {
      const rl = await checkRateLimit("session", clientHash, 20, 60);
      if (!rl.allowed) {
        return NextResponse.json(
          {
            error: "Too many voice session requests. Try text chat or wait a minute.",
            offerTextChat: true,
          },
          { status: 429 },
        );
      }

      const reservation = await reserveVoiceSlot(callId, maxSessions, 60);
      if (!reservation.allowed) {
        return NextResponse.json(
          {
            error: `All ${maxSessions} live voice channels are currently busy. Text chat is available right now.`,
            offerTextChat: true,
            activeSessions: reservation.activeCount,
          },
          { status: 429 },
        );
      }
      slotReserved = true;
    } catch {
      // Design Doc §13: Redis down -> reject new voice sessions, offer text chat
      return NextResponse.json(
        {
          error: "Voice admission control is temporarily unavailable. Please use text chat.",
          offerTextChat: true,
        },
        { status: 503 },
      );
    }
  }

  const roomName = `vox-${callId}`;
  const identity = `student-${callId.slice(0, 8)}`;

  try {
    const token = new AccessToken(apiKey, apiSecret, {
      identity,
      name: "Student",
      ttl: "10m",
    });

    token.addGrant({
      roomJoin: true,
      room: roomName,
      canPublish: true,
      canSubscribe: true,
      canPublishData: true,
    });

    token.roomConfig = new RoomConfiguration({
      agents: [
        new RoomAgentDispatch({
          agentName: resolvedAgentName,
          metadata: JSON.stringify({
            call_id: callId,
            slug,
            client_hash: clientHash,
          }),
        }),
      ],
    });

    const jwt = await token.toJwt();

    return NextResponse.json({
      token: jwt,
      serverUrl,
      roomName,
      callId,
      slug,
    });
  } catch (err) {
    if (slotReserved) {
      await releaseVoiceSlot(callId);
    }
    return NextResponse.json(
      {
        error: err instanceof Error ? err.message : "Failed to issue session token.",
      },
      { status: 500 },
    );
  }
}
