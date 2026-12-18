"use client";

import { FormEvent, useRef, useState } from "react";
import { Loader2, Send } from "lucide-react";
import type { SourceItem } from "@/lib/citations";
import { HelpRequestBox } from "./HelpRequestBox";
import { SourceCards } from "./SourceCards";

interface ChatTurn {
  id: string;
  role: "user" | "assistant";
  text: string;
  sources?: SourceItem[];
}

export function TextChatPanel({ slug }: { slug: string }) {
  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [input, setInput] = useState("");
  const [batch, setBatch] = useState("");
  const [streaming, setStreaming] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const endRef = useRef<HTMLDivElement | null>(null);

  const sendMessage = async (e: FormEvent) => {
    e.preventDefault();
    const text = input.trim();
    if (!text || streaming) return;

    const userTurn: ChatTurn = {
      id: crypto.randomUUID(),
      role: "user",
      text,
    };
    const assistantId = crypto.randomUUID();
    const nextTurns = [...turns, userTurn];

    setTurns([...nextTurns, { id: assistantId, role: "assistant", text: "" }]);
    setInput("");
    setError(null);
    setStreaming(true);

    try {
      const resp = await fetch("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          slug,
          batch: batch.trim() || undefined,
          messages: nextTurns.map((t) => ({ role: t.role, content: t.text })),
        }),
      });

      if (!resp.ok || !resp.body) {
        const errPayload = (await resp.json().catch(() => ({}))) as { error?: string };
        throw new Error(errPayload.error || `Request failed (${resp.status})`);
      }

      const reader = resp.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      let currentEvent = "message";

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });

        const lines = buffer.split("\n");
        buffer = lines.pop() ?? "";

        for (const rawLine of lines) {
          const line = rawLine.trimEnd();
          if (line.startsWith("event:")) {
            currentEvent = line.slice(6).trim();
          } else if (line.startsWith("data:")) {
            const rawJson = line.slice(5).trim();
            if (!rawJson) continue;
            try {
              const data = JSON.parse(rawJson) as {
                text?: string;
                sources?: SourceItem[];
                message?: string;
              };

              if (currentEvent === "delta" && data.text) {
                setTurns((prev) =>
                  prev.map((t) =>
                    t.id === assistantId ? { ...t, text: t.text + data.text } : t,
                  ),
                );
              } else if (currentEvent === "replace" && typeof data.text === "string") {
                setTurns((prev) =>
                  prev.map((t) =>
                    t.id === assistantId ? { ...t, text: data.text ?? "" } : t,
                  ),
                );
              } else if (currentEvent === "sources" && Array.isArray(data.sources)) {
                setTurns((prev) =>
                  prev.map((t) =>
                    t.id === assistantId ? { ...t, sources: data.sources } : t,
                  ),
                );
              } else if (currentEvent === "error" && data.message) {
                setError(data.message);
              }
            } catch {
              // ignore malformed SSE chunk
            }
          }
        }
        endRef.current?.scrollIntoView({ behavior: "smooth" });
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to send message.");
    } finally {
      setStreaming(false);
    }
  };

  return (
    <div className="flex-1 flex flex-col gap-3">
      <div className="flex items-center justify-between gap-2 rounded-xl bg-slate-900/70 border border-slate-800 px-3 py-2">
        <span className="text-xs text-slate-400">
          Admission batch (optional):
        </span>
        <input
          type="text"
          value={batch}
          onChange={(e) => setBatch(e.target.value)}
          placeholder="e.g. 2022-23 or 2024"
          className="w-40 sm:w-48 rounded-lg bg-slate-950 border border-slate-800 px-2.5 py-1 text-xs text-slate-200 placeholder:text-slate-600 focus:outline-none focus:border-indigo-500"
        />
      </div>

      <div className="flex-1 min-h-[280px] max-h-[55vh] overflow-y-auto rounded-2xl bg-slate-900/60 border border-slate-800 p-4 space-y-4">
        {turns.length === 0 && (
          <div className="text-center py-10 space-y-2">
            <p className="text-sm text-slate-300 font-medium">
              Ask an academic question in text
            </p>
            <p className="text-xs text-slate-500 max-w-sm mx-auto">
              Answers cite retrieved sections from official manuals with direct
              page links.
            </p>
          </div>
        )}

        {turns.map((turn) => (
          <div
            key={turn.id}
            className={`flex flex-col ${
              turn.role === "user" ? "items-end" : "items-start"
            }`}
          >
            <span className="text-[10px] font-medium text-slate-500 mb-1 px-1">
              {turn.role === "user" ? "You" : "VoxCite"}
            </span>
            <div
              className={`rounded-2xl px-3.5 py-2.5 text-sm leading-relaxed max-w-[90%] ${
                turn.role === "user"
                  ? "bg-indigo-600/85 text-white"
                  : "bg-slate-800/90 text-slate-100"
              }`}
            >
              {turn.text || (streaming ? "Thinking..." : "")}
            </div>
            {turn.role === "assistant" && turn.sources && (
              <div className="w-full max-w-[95%]">
                <SourceCards sources={turn.sources} />
              </div>
            )}
          </div>
        ))}
        <div ref={endRef} />
      </div>

      {error && (
        <p className="text-xs text-rose-300 bg-rose-950/40 border border-rose-800/60 rounded-xl px-3 py-2">
          {error}
        </p>
      )}

      <form onSubmit={(e) => void sendMessage(e)} className="flex gap-2">
        <input
          type="text"
          value={input}
          onChange={(e) => setInput(e.target.value)}
          placeholder="Ask about CGPA, add/drop, MOOCs, branch change..."
          disabled={streaming}
          className="flex-1 rounded-full bg-slate-900 border border-slate-700 px-4 py-3 text-sm text-white placeholder:text-slate-500 focus:outline-none focus:border-indigo-500"
        />
        <button
          type="submit"
          disabled={streaming || !input.trim()}
          className="inline-flex items-center justify-center gap-1.5 rounded-full bg-indigo-600 hover:bg-indigo-500 disabled:opacity-50 px-5 py-3 text-sm font-semibold text-white transition cursor-pointer"
        >
          {streaming ? (
            <Loader2 className="w-4 h-4 animate-spin" />
          ) : (
            <Send className="w-4 h-4" />
          )}
          <span className="hidden sm:inline">Send</span>
        </button>
      </form>
      <HelpRequestBox />
    </div>
  );
}
