"use client";

import { ExternalLink, FileText } from "lucide-react";
import type { SourceItem } from "@/lib/citations";

export function SourceCards({ sources }: { sources: SourceItem[] }) {
  if (!sources || sources.length === 0) return null;

  return (
    <div className="mt-2.5 grid gap-2 sm:grid-cols-2">
      {sources.map((src) => (
        <a
          key={`${src.id}-${src.url}`}
          href={src.url}
          target="_blank"
          rel="noopener noreferrer"
          className="group rounded-xl border border-slate-300/80 bg-white/90 hover:border-indigo-500/60 hover:bg-white p-3 text-left transition flex flex-col gap-1.5"
        >
          <div className="flex items-center justify-between gap-2">
            <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-indigo-600">
              <FileText className="w-3.5 h-3.5 shrink-0" />
              <span className="font-mono">[{src.id}]</span>
              <span className="truncate text-slate-900">{src.title}</span>
            </span>
            <ExternalLink className="w-3.5 h-3.5 shrink-0 text-slate-500 group-hover:text-indigo-600" />
          </div>
          <div className="text-[11px] text-slate-500">
            {src.page !== null ? `Page ${src.page}` : "Web source"}
          </div>
          <p className="text-xs text-slate-600 line-clamp-3 leading-relaxed">
            {src.snippet}
          </p>
        </a>
      ))}
    </div>
  );
}
