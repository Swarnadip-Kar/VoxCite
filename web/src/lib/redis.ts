import { createHash } from "node:crypto";

export const ACTIVE_SESSIONS_KEY = "vox:active_sessions";
export const AGENT_CACHE_PREFIX = "vox:agent_cfg:";

export function hasRedisConfig(): boolean {
  return Boolean(
    process.env.UPSTASH_REDIS_REST_URL?.trim() &&
      process.env.UPSTASH_REDIS_REST_TOKEN?.trim(),
  );
}

export async function redisCommand<T = unknown>(
  args: Array<string | number>,
  timeoutMs = 3500,
): Promise<T> {
  const baseUrl = process.env.UPSTASH_REDIS_REST_URL?.trim()?.replace(/\/+$/, "");
  const token = process.env.UPSTASH_REDIS_REST_TOKEN?.trim();
  if (!baseUrl || !token) {
    throw new Error("Upstash Redis REST credentials are not configured.");
  }

  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);

  try {
    const resp = await fetch(baseUrl, {
      method: "POST",
      headers: {
        Authorization: `Bearer ${token}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify(args),
      signal: controller.signal,
    });

    if (!resp.ok) {
      const text = await resp.text().catch(() => "");
      throw new Error(`Upstash HTTP ${resp.status}: ${text.slice(0, 160)}`);
    }

    const payload = (await resp.json()) as { result?: T; error?: string };
    if (payload.error) {
      throw new Error(`Upstash Redis error: ${payload.error}`);
    }
    return payload.result as T;
  } finally {
    clearTimeout(timer);
  }
}

const RESERVE_SLOT_LUA = `
local key = KEYS[1]
local now = tonumber(ARGV[1])
local expiry = tonumber(ARGV[2])
local max_slots = tonumber(ARGV[3])
local member = ARGV[4]
local key_ttl = tonumber(ARGV[5])

redis.call('ZREMRANGEBYSCORE', key, '-inf', now)
local count = redis.call('ZCARD', key)
if count >= max_slots then
  return {0, count}
end
redis.call('ZADD', key, expiry, member)
redis.call('EXPIRE', key, key_ttl)
return {1, count + 1}
`;

const RATE_LIMIT_LUA = `
local key = KEYS[1]
local window = tonumber(ARGV[1])
local limit = tonumber(ARGV[2])
local count = redis.call('INCR', key)
if count == 1 then
  redis.call('EXPIRE', key, window)
end
if count > limit then
  return {0, count}
end
return {1, count}
`;

export interface SlotReservationResult {
  allowed: boolean;
  activeCount: number;
}

export async function reserveVoiceSlot(
  callId: string,
  maxSessions: number,
  slotTtlSeconds = 60,
): Promise<SlotReservationResult> {
  const nowSec = Math.floor(Date.now() / 1000);
  const expirySec = nowSec + slotTtlSeconds;
  const result = await redisCommand<[number, number]>([
    "EVAL",
    RESERVE_SLOT_LUA,
    1,
    ACTIVE_SESSIONS_KEY,
    nowSec,
    expirySec,
    maxSessions,
    callId,
    slotTtlSeconds + 300,
  ]);
  return {
    allowed: Number(result?.[0]) === 1,
    activeCount: Number(result?.[1] ?? 0),
  };
}

export async function releaseVoiceSlot(callId: string): Promise<void> {
  if (!hasRedisConfig()) return;
  await redisCommand(["ZREM", ACTIVE_SESSIONS_KEY, callId]).catch(() => undefined);
}

export async function checkRateLimit(
  scope: string,
  clientHash: string,
  maxRequests: number,
  windowSeconds: number,
): Promise<{ allowed: boolean; count: number }> {
  if (!hasRedisConfig()) {
    return { allowed: true, count: 0 };
  }
  const key = `vox:rl:${scope}:${clientHash}`;
  const result = await redisCommand<[number, number]>([
    "EVAL",
    RATE_LIMIT_LUA,
    1,
    key,
    windowSeconds,
    maxRequests,
  ]);
  return {
    allowed: Number(result?.[0]) === 1,
    count: Number(result?.[1] ?? 0),
  };
}

export function hashClientIp(rawIp: string): string {
  const salt = process.env.COOKIE_SECRET?.trim() || process.env.LIVEKIT_API_SECRET?.trim() || "voxcite";
  return createHash("sha256").update(`${salt}:${rawIp}`).digest("hex").slice(0, 24);
}

export function extractClientIp(request: Request): string {
  const fwd = request.headers.get("x-forwarded-for");
  if (fwd) {
    return fwd.split(",")[0].trim() || "unknown";
  }
  return request.headers.get("x-real-ip")?.trim() || "local";
}
