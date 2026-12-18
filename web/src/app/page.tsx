import { ViewTransition } from "react";
import Link from "next/link";
import { ArrowRight, ExternalLink, ShieldCheck, Sparkle } from "lucide-react";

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
  {
    title: "Courses of Study",
    url: "https://www.iitbhilai.ac.in/index.php?pid=new_schedule_programs",
  },
];

const LANGUAGES = ["English", "हिंदी", "বাংলা", "தமிழ்", "తెలుగు", "मराठी"];

export default function HomePage() {
  return (
    <ViewTransition
      enter={{ "nav-forward": "nav-forward", "nav-back": "nav-back", default: "none" }}
      exit={{ "nav-forward": "nav-forward", "nav-back": "nav-back", default: "none" }}
      default="none"
    >
    <main className="relative min-h-screen overflow-hidden bg-[#FBFBFD] text-[#1E2033] flex flex-col items-center px-4 py-16 sm:py-24">
      {/* Sarvam-style soft indigo gradient atmosphere */}
      <div
        aria-hidden="true"
        className="pointer-events-none absolute left-1/2 top-[-20%] h-[480px] w-[720px] max-w-none -translate-x-1/2 rounded-full opacity-40 blur-[100px]"
        style={{
          background:
            "radial-gradient(ellipse, #A5BBFC 0%, #D5E2FF 40%, transparent 70%)",
        }}
      />
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-x-0 top-0 h-28 bg-gradient-to-b from-white to-transparent"
      />

      <div className="relative z-10 flex w-full max-w-3xl flex-col items-center text-center">
        <Sparkle className="h-5 w-5 text-sr-indigo-700" aria-hidden="true" />

        <div className="mt-5 flex w-fit flex-col items-center gap-2.5">
          <div
            aria-hidden="true"
            className="h-px w-full"
            style={{
              background: "radial-gradient(circle, #6a88e2 0%, transparent 100%)",
            }}
          />
          <p className="px-6 text-sm font-medium tracking-wide text-sr-indigo-900 sm:text-base">
            IIT Bhilai · Grounded Academic Voice AI
          </p>
          <div
            aria-hidden="true"
            className="h-px w-full"
            style={{
              background: "radial-gradient(circle, #6a88e2 0%, transparent 100%)",
            }}
          />
        </div>

        <h1 className="mt-8 max-w-3xl font-display text-[44px] leading-[1.05] tracking-tight text-[#1E2033] md:text-[64px]">
          Ask IIT Bhilai anything.
          <br />
          Hear the{" "}
          <span className="bg-gradient-to-r from-sr-indigo-600 to-sr-indigo-400 bg-clip-text text-transparent">
            cited
          </span>{" "}
          answer.
        </h1>

        <p className="mt-5 w-full max-w-xl text-base leading-relaxed text-slate-600 md:text-lg">
          A real-time voice and text assistant over official institute documents —
          every factual answer cites its source. Speak to it in the language
          you are comfortable with.
        </p>

        <div className="mt-5 flex flex-wrap items-center justify-center gap-2">
          {LANGUAGES.map((language) => (
            <span
              key={language}
              className="rounded-full border border-slate-200 bg-white px-3 py-1 text-xs font-medium text-slate-600 shadow-sm"
            >
              {language}
            </span>
          ))}
        </div>

        <div className="mt-9 flex flex-wrap items-center justify-center gap-4">
          <Link
            href="/a/academic"
            transitionTypes={["nav-forward"]}
            className="inline-flex min-h-[48px] items-center gap-2 rounded-full bg-[linear-gradient(to_bottom,#3A3F5C,#1E2033)] px-7 py-3 text-base font-medium text-white shadow-lg shadow-indigo-900/20 transition active:scale-[0.97]"
          >
            Open Academic Assistant
            <ArrowRight className="h-4 w-4" />
          </Link>
          <Link
            href="/about"
            transitionTypes={["nav-forward"]}
            className="inline-flex min-h-[48px] items-center gap-2 rounded-full bg-[linear-gradient(to_bottom,#FFFFFF,#F0F1F5)] px-7 py-3 text-base font-medium text-[#1E2033] shadow-[inset_0_0_0_1px_rgba(30,32,51,0.14)] transition active:scale-[0.97]"
          >
            Architecture &amp; Limits
          </Link>
        </div>

        <Link
          href="/admin"
          transitionTypes={["nav-forward"]}
          className="mt-5 text-sm font-medium text-slate-500 underline-offset-4 transition hover:text-[#1E2033] hover:underline"
        >
          Operator Console
        </Link>

        <section className="mt-16 w-full max-w-xl text-left">
          <p className="text-center text-xs font-semibold uppercase tracking-[2px] text-slate-400">
            Official documents
          </p>
          <ul className="mt-5 divide-y divide-slate-200/80 rounded-3xl border border-slate-200 bg-white shadow-sm">
            {OFFICIAL_DOCS.map((doc) => (
              <li key={doc.url}>
                <a
                  href={doc.url}
                  target="_blank"
                  rel="noreferrer"
                  className="group flex items-center justify-between px-5 py-3.5 text-sm font-medium text-slate-700 transition hover:bg-[#F5F7FF] hover:text-sr-indigo-700"
                >
                  {doc.title}
                  <ExternalLink className="h-4 w-4 shrink-0 text-slate-300 transition group-hover:text-sr-indigo-600" />
                </a>
              </li>
            ))}
          </ul>
        </section>

        <div className="mt-10 flex max-w-xl items-start gap-2.5 text-left text-xs leading-relaxed text-slate-500">
          <ShieldCheck className="mt-0.5 h-4 w-4 shrink-0 text-sr-indigo-600" />
          <span>
            Created by <strong>Swarnadip Kar</strong> — IIT Bhilai CSE 2027 · DUGC CSE
            Representative (2025–2027) ·{" "}
            <a
              href="https://github.com/Swarnadip-Kar/VoxCite"
              target="_blank"
              rel="noreferrer"
              className="font-medium text-sr-indigo-700 underline-offset-2 hover:underline"
            >
              GitHub
            </a>
            . Every factual answer cites official documents; verify critical rules
            and dates with the academic office.
          </span>
        </div>
      </div>
    </main>
    </ViewTransition>
  );
}
