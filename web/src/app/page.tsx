import Link from "next/link";
import { ArrowRight, ExternalLink, Info, Mic, Settings, ShieldCheck } from "lucide-react";

// Same official sources the assistant retrieves from (ingest/documents.yaml).
const OFFICIAL_DOCS = [
  { title: "UG Manual", url: "https://www.iitbhilai.ac.in/index.php?pid=ug_manual" },
  {
    title: "Students' Handbook (July 2023)",
    url: "https://www.iitbhilai.ac.in/index.php?pid=aca_handbook_pdf",
  },
  {
    title: "Academic Calendar 2026-27 Monsoon",
    url: "https://www.iitbhilai.ac.in/index.php?pid=acad_course_2026_27M",
  },
  {
    title: "Academic Calendar 2026-27 Winter & Summer",
    url: "https://www.iitbhilai.ac.in/index.php?pid=acad_course_2026_27W",
  },
  {
    title: "CCPS Placement & Internship",
    url: "https://www.iitbhilai.ac.in/index.php?pid=placement",
  },
];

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

        <div>
          <p className="text-xs font-semibold uppercase tracking-wide text-slate-400">
            Official documents
          </p>
          <ul className="mt-2 space-y-1.5">
            {OFFICIAL_DOCS.map((doc) => (
              <li key={doc.url}>
                <a
                  href={doc.url}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1.5 text-sm text-indigo-300 hover:text-indigo-200 hover:underline"
                >
                  <ExternalLink className="w-3.5 h-3.5 shrink-0" />
                  {doc.title}
                </a>
              </li>
            ))}
          </ul>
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
