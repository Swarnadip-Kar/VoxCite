import { NextResponse } from "next/server";

export async function GET() {
  return NextResponse.json({
    status: "ok",
    milestone: "M1",
    timestamp: new Date().toISOString(),
  });
}
