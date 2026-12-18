import { NextResponse } from "next/server";
import {
  adminCookieOptions,
  signAdminToken,
  verifyAdminPassword,
} from "@/lib/auth";
import { isAdminAuthenticated } from "@/lib/auth-server";
import { checkRateLimit, extractClientIp, hashClientIp } from "@/lib/redis";

export async function GET() {
  const configured = Boolean(
    process.env.ADMIN_PASSWORD_HASH?.trim() &&
      (process.env.COOKIE_SECRET?.trim()?.length ?? 0) >= 16,
  );
  const authenticated = configured ? await isAdminAuthenticated() : false;
  return NextResponse.json({ configured, authenticated });
}

export async function POST(request: Request) {
  if (
    !process.env.ADMIN_PASSWORD_HASH?.trim() ||
    (process.env.COOKIE_SECRET?.trim()?.length ?? 0) < 16
  ) {
    return NextResponse.json(
      {
        error:
          "Admin login is not configured. Set ADMIN_PASSWORD_HASH and COOKIE_SECRET (16+ chars) in environment.",
      },
      { status: 503 },
    );
  }

  const clientHash = hashClientIp(extractClientIp(request));
  try {
    const rl = await checkRateLimit("admin_login", clientHash, 10, 300);
    if (!rl.allowed) {
      return NextResponse.json(
        { error: "Too many login attempts. Wait 5 minutes before trying again." },
        { status: 429 },
      );
    }
  } catch {
    // allow login check if Redis is temporarily unreachable
  }

  let body: { password?: string } = {};
  try {
    body = (await request.json()) as { password?: string };
  } catch {
    return NextResponse.json({ error: "Invalid JSON body." }, { status: 400 });
  }

  const password = body.password ?? "";
  if (!verifyAdminPassword(password)) {
    return NextResponse.json({ error: "Invalid password." }, { status: 401 });
  }

  const isHttps =
    request.headers.get("x-forwarded-proto") === "https" ||
    request.url.startsWith("https://");
  const token = signAdminToken();
  const res = NextResponse.json({ authenticated: true });
  res.cookies.set({
    ...adminCookieOptions(isHttps),
    value: token,
  });
  return res;
}
