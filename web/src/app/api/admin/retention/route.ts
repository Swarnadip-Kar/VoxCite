import { NextResponse } from "next/server";
import { isAdminAuthenticated } from "@/lib/auth-server";
import { getPool, hasDatabaseUrl } from "@/lib/db";

export async function POST() {
  if (!(await isAdminAuthenticated())) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }
  if (!hasDatabaseUrl()) {
    return NextResponse.json({ error: "DATABASE_URL not configured." }, { status: 503 });
  }

  const pool = getPool();
  // Design Doc §13: Delete transcripts after 30 days
  const res = await pool.query(
    `
    delete from calls
    where started_at < now() - interval '30 days'
    returning id
    `,
  );

  return NextResponse.json({
    deletedCalls: res.rowCount ?? 0,
    retentionDays: 30,
  });
}
