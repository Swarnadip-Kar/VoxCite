import Link from "next/link";
import { ArrowLeft, Cpu, Database, Layers, ShieldCheck } from "lucide-react";

export default function AboutPage() {
  return (
    <main className="min-h-screen bg-slate-950 text-slate-100 px-4 py-10">
      <div className="max-w-4xl mx-auto space-y-8">
        <div className="flex items-center justify-between">
          <div>
            <h1 className="text-2xl font-bold text-white">VoxCite Architecture &amp; Limits</h1>
            <p className="text-xs text-slate-400 mt-1">
              Browser-native voice AI platform with grounded academic citations
            </p>
          </div>
          <Link
            href="/"
            className="inline-flex items-center gap-1.5 rounded-full bg-slate-900 border border-slate-700 px-4 py-2 text-xs text-slate-200 hover:border-slate-500"
          >
            <ArrowLeft className="w-3.5 h-3.5" />
            Home
          </Link>
        </div>

        <section className="rounded-2xl bg-slate-900 border border-slate-800 p-6 space-y-3">
          <h2 className="text-sm font-semibold text-white flex items-center gap-2">
            <Layers className="w-4 h-4 text-indigo-400" />
            System Topology
          </h2>
          <pre className="overflow-x-auto rounded-xl bg-slate-950 border border-slate-800 p-4 text-xs text-slate-300 leading-relaxed font-mono">{`Browser (Student / Mobile WebRTC + SSE)
  |-- HTTPS --> Next.js on Vercel (/api/session, /api/chat, /api/help, /admin)
  |-- WebRTC -> LiveKit Cloud SFU (ap-south)
                  |
                  v
            Python Agent Worker (one job per session)
              VAD (Silero) -> TurnDetector -> STT (Deepgram Nova-3 multi)
              -> on_user_turn_completed (Neon pgvector + FTS RRF search)
              -> LLM (Groq gpt-oss-120b -> gpt-oss-20b fallback)
              -> TTS (Deepgram Aura-2) + LiveKit DataChannel citations
                  |
                  +--> Redis Streams (call-events) --> In-process DB Consumer --> Neon Postgres`}</pre>
        </section>

        <section className="grid gap-4 sm:grid-cols-2">
          <div className="rounded-2xl bg-slate-900 border border-slate-800 p-5 space-y-2.5">
            <h2 className="text-sm font-semibold text-white flex items-center gap-2">
              <Cpu className="w-4 h-4 text-indigo-400" />
              Free-Tier Allowances &amp; Guardrails
            </h2>
            <ul className="text-xs text-slate-300 space-y-1.5 list-disc pl-4">
              <li>LiveKit Build: 1,000 agent min/mo, 5 concurrent sessions (capped at 4).</li>
              <li>Session limits: 60s idle timeout, 5 min max duration, 10–20s cold start wake notice.</li>
              <li>Upstash Redis: atomic Lua slot reservation + rate limiting (500k commands/mo).</li>
              <li>Neon Postgres: 1 GB storage, 100 CU-hours/mo, zero keep-alive pings.</li>
              <li>Groq &amp; Deepgram: fallback across models, preemptive generation disabled to save tokens.</li>
            </ul>
          </div>

          <div className="rounded-2xl bg-slate-900 border border-slate-800 p-5 space-y-2.5">
            <h2 className="text-sm font-semibold text-white flex items-center gap-2">
              <Database className="w-4 h-4 text-indigo-400" />
              Grounding &amp; Durability
            </h2>
            <ul className="text-xs text-slate-300 space-y-1.5 list-disc pl-4">
              <li>Hybrid retrieval: top-20 pgvector cosine (768-dim Gemini Embedding 2) + top-20 Postgres FTS merged via RRF.</li>
              <li>Code-only citations: LLM emits <code>[S1]..[S3]</code>; server attaches verified URLs and page numbers.</li>
              <li>DB outage resilience: transcripts queue in Redis Streams (<code>XAUTOCLAIM</code> + <code>on conflict do nothing</code>) and never block speech.</li>
              <li>Privacy: no audio storage, hashed IPs only, 30-day transcript purge support.</li>
            </ul>
          </div>
        </section>

        <section className="rounded-2xl bg-slate-900 border border-slate-800 p-5 space-y-2">
          <h2 className="text-sm font-semibold text-white flex items-center gap-2">
            <ShieldCheck className="w-4 h-4 text-emerald-400" />
            Trade-offs &amp; Scaling Notes
          </h2>
          <p className="text-xs text-slate-300 leading-relaxed">
            LiveKit&apos;s free Build tier allows one hosted agent and no separate always-on worker, so
            the Redis Streams DB consumer runs as a background task inside the agent worker process
            rather than a standalone service. See <code>docs/results.md</code> and{" "}
            <code>README.md</code> for measured golden-set accuracy, p50/p95 latencies, and the
            10,000-concurrent-calls scaling architecture.
          </p>
        </section>
      </div>
    </main>
  );
}
