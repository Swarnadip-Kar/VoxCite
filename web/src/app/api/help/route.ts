import { NextResponse } from "next/server";
import { getPool, hasDatabaseUrl } from "@/lib/db";
import { checkRateLimit, extractClientIp, hashClientIp } from "@/lib/redis";

interface HelpRequestBody {
  question?: string;
  contactEmail?: string;
  callId?: string;
}

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

export async function POST(request: Request) {
  let body: HelpRequestBody = {};
  try {
    body = (await request.json()) as HelpRequestBody;
  } catch {
    return NextResponse.json({ error: "Invalid JSON body." }, { status: 400 });
  }

  const question = (body.question ?? "").trim();
  if (question.length < 5 || question.length > 1000) {
    return NextResponse.json(
      { error: "Please enter a question between 5 and 1000 characters." },
      { status: 400 },
    );
  }

  const contactEmail = body.contactEmail?.trim() || null;
  if (contactEmail && !EMAIL_RE.test(contactEmail)) {
    return NextResponse.json(
      { error: "Please enter a valid email address or leave it blank." },
      { status: 400 },
    );
  }

  const callId = body.callId && UUID_RE.test(body.callId) ? body.callId : null;

  const clientHash = hashClientIp(extractClientIp(request));
  try {
    const rl = await checkRateLimit("help", clientHash, 10, 300);
    if (!rl.allowed) {
      return NextResponse.json(
        { error: "Too many help requests. Please wait a few minutes or email doaa@iitbhilai.ac.in." },
        { status: 429 },
      );
    }
  } catch {
    // Allow help request even if Redis rate-limit check fails
  }

  if (!hasDatabaseUrl()) {
    return NextResponse.json(
      {
        error: "Database is not configured. Please email doaa@iitbhilai.ac.in directly.",
      },
      { status: 503 },
    );
  }

  const id = crypto.randomUUID();
  try {
    const pool = getPool();
    await pool.query(
      `insert into help_requests (id, call_id, question, contact_email, status)
       values ($1, $2, $3, $4, 'open')`,
      [id, callId, question, contactEmail],
    );
    return NextResponse.json(
      {
        id,
        status: "open",
        officeEmail: "doaa@iitbhilai.ac.in",
      },
      { status: 201 },
    );
  } catch {
    return NextResponse.json(
      {
        error: "Could not save help request right now. Please contact doaa@iitbhilai.ac.in.",
      },
      { status: 503 },
    );
  }
}
