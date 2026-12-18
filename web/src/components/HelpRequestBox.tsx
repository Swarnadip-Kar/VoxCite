"use client";

import { FormEvent, useState } from "react";
import { CheckCircle2, HelpCircle, Loader2 } from "lucide-react";

export function HelpRequestBox({ callId }: { callId?: string }) {
  const [open, setOpen] = useState(false);
  const [question, setQuestion] = useState("");
  const [email, setEmail] = useState("");
  const [consent, setConsent] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [savedInfo, setSavedInfo] = useState<{ id: string; officeEmail: string } | null>(null);

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    if (email.trim() && !consent) {
      setError("Please confirm consent to store your email, or clear the email field.");
      return;
    }

    setSubmitting(true);
    try {
      const resp = await fetch("/api/help", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          question: question.trim(),
          contactEmail: email.trim() || undefined,
          callId,
        }),
      });
      const data = (await resp.json()) as {
        id?: string;
        officeEmail?: string;
        error?: string;
      };
      if (!resp.ok || !data.id) {
        throw new Error(data.error || "Could not submit help request.");
      }
      setSavedInfo({
        id: data.id,
        officeEmail: data.officeEmail || "doaa@iitbhilai.ac.in",
      });
      setQuestion("");
      setEmail("");
      setConsent(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not submit help request.");
    } finally {
      setSubmitting(false);
    }
  };

  if (!open) {
    return (
      <div className="flex justify-end">
        <button
          type="button"
          onClick={() => {
            setOpen(true);
            setSavedInfo(null);
          }}
          className="inline-flex items-center gap-1.5 text-xs text-slate-500 hover:text-indigo-600 transition cursor-pointer"
        >
          <HelpCircle className="w-3.5 h-3.5" />
          Can&apos;t find an answer? Create a help request
        </button>
      </div>
    );
  }

  return (
    <div className="rounded-2xl border border-slate-200 bg-white/80 p-4 space-y-3">
      <div className="flex items-center justify-between">
        <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-600">
          Academic Office Help Request
        </h3>
        <button
          type="button"
          onClick={() => setOpen(false)}
          className="text-xs text-slate-500 hover:text-slate-600 cursor-pointer"
        >
          Close
        </button>
      </div>

      {savedInfo ? (
        <div className="rounded-xl bg-emerald-950/40 border border-emerald-800/60 p-3 text-xs text-emerald-200 flex items-start gap-2">
          <CheckCircle2 className="w-4 h-4 shrink-0 mt-0.5 text-emerald-400" />
          <span>
            Saved ticket <span className="font-mono">{savedInfo.id.slice(0, 8)}</span>. No email is
            sent automatically — please contact{" "}
            <a href={`mailto:${savedInfo.officeEmail}`} className="underline">
              {savedInfo.officeEmail}
            </a>{" "}
            for official confirmation.
          </span>
        </div>
      ) : (
        <form onSubmit={(e) => void handleSubmit(e)} className="space-y-2.5">
          <textarea
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            placeholder="Describe your academic question..."
            rows={2}
            required
            className="w-full rounded-xl bg-[#FBFBFD] border border-slate-200 px-3 py-2 text-xs text-[#1E2033] placeholder:text-slate-600 focus:outline-none focus:border-indigo-500"
          />
          <input
            type="email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            placeholder="Optional contact email"
            className="w-full rounded-xl bg-[#FBFBFD] border border-slate-200 px-3 py-2 text-xs text-[#1E2033] placeholder:text-slate-600 focus:outline-none focus:border-indigo-500"
          />
          {email.trim().length > 0 && (
            <label className="flex items-start gap-2 text-[11px] text-slate-500 cursor-pointer">
              <input
                type="checkbox"
                checked={consent}
                onChange={(e) => setConsent(e.target.checked)}
                className="mt-0.5"
              />
              <span>I consent to storing my email with this help request.</span>
            </label>
          )}
          {error && <p className="text-xs text-rose-700">{error}</p>}
          <button
            type="submit"
            disabled={submitting || question.trim().length < 5}
            className="inline-flex items-center justify-center gap-1.5 rounded-full bg-[#23253D] hover:bg-[#32354F] disabled:opacity-50 px-4 py-2 text-xs font-semibold text-white cursor-pointer"
          >
            {submitting && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
            Save Help Request
          </button>
        </form>
      )}
    </div>
  );
}
