import { createHash, createHmac, scryptSync, timingSafeEqual } from "node:crypto";

export const ADMIN_COOKIE_NAME = "voxcite_admin";
const SESSION_MAX_AGE_SECONDS = 60 * 60 * 12; // 12 hours

function getCookieSecret(): string {
  const secret = process.env.COOKIE_SECRET?.trim();
  if (!secret || secret.length < 16) {
    throw new Error("COOKIE_SECRET (at least 16 chars) is required for admin sessions.");
  }
  return secret;
}

/**
 * Verify password against ADMIN_PASSWORD_HASH.
 * Supports:
 * - "scrypt:<saltHex>:<hashHex>" (recommended)
 * - 64-char SHA-256 hex digest (easy CLI generation via `shasum -a 256`)
 */
export function verifyAdminPassword(password: string, storedHash?: string): boolean {
  const expected = (storedHash ?? process.env.ADMIN_PASSWORD_HASH ?? "").trim();
  if (!expected || !password) return false;

  if (expected.startsWith("scrypt:")) {
    const parts = expected.split(":");
    if (parts.length !== 3) return false;
    const [, saltHex, hashHex] = parts;
    const expectedBuf = Buffer.from(hashHex, "hex");
    if (expectedBuf.length === 0) return false;
    const actualBuf = scryptSync(password, saltHex, expectedBuf.length);
    return (
      actualBuf.length === expectedBuf.length &&
      timingSafeEqual(actualBuf, expectedBuf)
    );
  }

  if (/^[a-fA-F0-9]{64}$/.test(expected)) {
    const actualHex = createHash("sha256").update(password, "utf8").digest("hex");
    const actualBuf = Buffer.from(actualHex, "hex");
    const expectedBuf = Buffer.from(expected.toLowerCase(), "hex");
    return (
      actualBuf.length === expectedBuf.length &&
      timingSafeEqual(actualBuf, expectedBuf)
    );
  }

  return false;
}

export function signAdminToken(secretOverride?: string): string {
  const secret = secretOverride ?? getCookieSecret();
  const payloadObj = {
    role: "owner",
    exp: Math.floor(Date.now() / 1000) + SESSION_MAX_AGE_SECONDS,
  };
  const payloadB64 = Buffer.from(JSON.stringify(payloadObj), "utf8").toString("base64url");
  const sigB64 = createHmac("sha256", secret).update(payloadB64).digest("base64url");
  return `${payloadB64}.${sigB64}`;
}

export function verifyAdminToken(token: string | undefined, secretOverride?: string): boolean {
  if (!token) return false;
  const dot = token.indexOf(".");
  if (dot <= 0) return false;

  const payloadB64 = token.slice(0, dot);
  const sigB64 = token.slice(dot + 1);
  if (!payloadB64 || !sigB64) return false;

  let secret: string;
  try {
    secret = secretOverride ?? getCookieSecret();
  } catch {
    return false;
  }

  const expectedSig = createHmac("sha256", secret).update(payloadB64).digest("base64url");
  const a = Buffer.from(sigB64, "utf8");
  const b = Buffer.from(expectedSig, "utf8");
  if (a.length !== b.length || !timingSafeEqual(a, b)) {
    return false;
  }

  try {
    const decoded = JSON.parse(Buffer.from(payloadB64, "base64url").toString("utf8")) as {
      role?: string;
      exp?: number;
    };
    if (decoded.role !== "owner") return false;
    if (typeof decoded.exp !== "number" || decoded.exp < Math.floor(Date.now() / 1000)) {
      return false;
    }
    return true;
  } catch {
    return false;
  }
}

export function adminCookieOptions(isHttps = false) {
  return {
    name: ADMIN_COOKIE_NAME,
    httpOnly: true,
    sameSite: "lax" as const,
    secure: isHttps,
    path: "/",
    maxAge: SESSION_MAX_AGE_SECONDS,
  };
}
