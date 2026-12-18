import Link from "next/link";
import { ArrowRight, Info, Mic, Settings, ShieldCheck } from "lucide-react";

export default function HomePage() {
  return (
    <main className="min-h-screen bg-slate-950 text-slate-100 flex flex-col items-center justify-center px-4 py-12">
      <div className="max-w-lg w-full rounded-3xl bg-slate-900/80 border border-slate-800 p-7 sm:p-9 space-y-6 shadow-2xl">
        <div className="inline-flex items-center gap-2 rounded-full bg-indigo-500/10 border border-indigo-400/25 px-3 py-1 text-xs font-medium text-indigo-300">
          <Mic className="w-3.5 h-3.5" />
          VoxCite · Grounded Academic Voice AI
        </div>

        <div className="space-y-2">
          <h1 className="text-3xl font-bold tracking-tight text-white">
            VoxCite
          </h1>
          <p className="text-sm text-slate-400 leading-relaxed">
            Real-time browser voice and text academic assistant built on WebRTC
            (LiveKit), Deepgram Nova-3 / Aura-2, Groq, and pgvector hybrid search
            with verified official citations.
          </p>
        </div>

        <Link
          href="/a/academic"
          className="inline-flex items-center justify-center gap-2 w-full rounded-full bg-indigo-600 hover:bg-indigo-500 transition px-6 py-3.5 text-sm font-semibold text-white shadow-lg shadow-indigo-950/60"
        >
          Open Academic Assistant (/a/academic)
          <ArrowRight className="w-4 h-4" />
        </Link>

        <div className="grid grid-cols-2 gap-3">
          <Link
            href="/admin"
            className="inline-flex items-center justify-center gap-1.5 rounded-full bg-slate-800 hover:bg-slate-700 border border-slate-700 px-4 py-2.5 text-xs font-medium text-slate-200 transition"
          >
            <Settings className="w-3.5 h-3.5" />
            Operator Console
          </Link>
          <Link
            href="/about"
            className="inline-flex items-center justify-center gap-1.5 rounded-full bg-slate-800 hover:bg-slate-700 border border-slate-700 px-4 py-2.5 text-xs font-medium text-slate-200 transition"
          >
            <Info className="w-3.5 h-3.5" />
            Architecture &amp; Limits
          </Link>
        </div>

        <div className="flex items-start gap-2.5 rounded-xl bg-slate-950/70 border border-slate-800 p-3.5 text-xs text-slate-400">
          <ShieldCheck className="w-4 h-4 text-emerald-400 shrink-0 mt-0.5" />
          <span>
            Unofficial student project. Every factual answer cites official
            documents; verify critical rules and dates with the academic office.
          </span>
        </div>
      </div>
    </main>
  );
}
