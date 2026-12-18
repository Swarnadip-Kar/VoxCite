"use client";

import { FormEvent, ViewTransition, useCallback, useEffect, useState } from "react";
import Link from "next/link";
import {
  Activity,
  Bot,
  FileText,
  HelpCircle,
  KeyRound,
  Link2,
  Loader2,
  LogOut,
  RefreshCw,
  Trash2,
} from "lucide-react";

interface AgentRow {
  id: string;
  name: string;
  active_version_id: string | null;
  version: number | null;
  system_prompt: string | null;
  model_config: Record<string, unknown> | null;
  tool_config: Record<string, unknown> | null;
  retrieval_config: Record<string, unknown> | null;
  slugs: string[];
}

interface CallRow {
  id: string;
  channel: string;
  room_name: string | null;
  status: string;
  started_at: string;
  ended_at: string | null;
  end_reason: string | null;
  agent_version: number;
  agent_name: string;
  turn_count: number;
}

interface TurnRow {
  id: string;
  seq: number;
  speaker: string;
  transcript: string;
  citations: { sources?: Array<{ id: string; title: string; page: number | null }>; unverified?: boolean } | null;
  latency: Record<string, number> | null;
  interrupted: boolean;
  created_at: string;
}

interface DocumentRow {
  id: string;
  title: string;
  official_url: string;
  applies_to: string | null;
  academic_year: string | null;
  doc_type: string | null;
  status: string;
  fetched_at: string;
  chunk_count: number;
}

interface HelpRequestRow {
  id: string;
  call_id: string | null;
  question: string;
  contact_email: string | null;
  status: string;
  created_at: string;
}

interface LatencySummary {
  sampleCount: number;
  e2eP50Ms: number | null;
  e2eP95Ms: number | null;
  retrievalP50Ms: number | null;
  llmTtftP50Ms: number | null;
  ttsTtfbP50Ms: number | null;
  recentE2eMs: number[];
}

export default function AdminPage() {
  const [authChecked, setAuthChecked] = useState(false);
  const [configured, setConfigured] = useState(true);
  const [authenticated, setAuthenticated] = useState(false);
  const [password, setPassword] = useState("");
  const [loginError, setLoginError] = useState<string | null>(null);
  const [loginBusy, setLoginBusy] = useState(false);

  const [loading, setLoading] = useState(false);
  const [agents, setAgents] = useState<AgentRow[]>([]);
  const [selectedAgentId, setSelectedAgentId] = useState<string>("");
  const [promptDraft, setPromptDraft] = useState("");
  const [modelDraft, setModelDraft] = useState("");
  const [retrievalDraft, setRetrievalDraft] = useState("");
  const [slugInput, setSlugInput] = useState("academic");
  const [saveMessage, setSaveMessage] = useState<string | null>(null);

  const [calls, setCalls] = useState<CallRow[]>([]);
  const [selectedCallTurns, setSelectedCallTurns] = useState<TurnRow[] | null>(null);
  const [selectedCallId, setSelectedCallId] = useState<string | null>(null);
  const [documents, setDocuments] = useState<DocumentRow[]>([]);
  const [helpRequests, setHelpRequests] = useState<HelpRequestRow[]>([]);
  const [latency, setLatency] = useState<LatencySummary | null>(null);

  const loadDashboard = useCallback(async () => {
    setLoading(true);
    try {
      const [agentsRes, callsRes] = await Promise.all([
        fetch("/api/agents"),
        fetch("/api/calls"),
      ]);

      if (agentsRes.status === 401 || callsRes.status === 401) {
        setAuthenticated(false);
        return;
      }

      if (agentsRes.ok) {
        const aJson = (await agentsRes.json()) as { agents: AgentRow[] };
        setAgents(aJson.agents);
        if (aJson.agents.length > 0) {
          const first = aJson.agents[0];
          setSelectedAgentId((prev) => prev || first.id);
          setPromptDraft(first.system_prompt ?? "");
          setModelDraft(JSON.stringify(first.model_config ?? {}, null, 2));
          setRetrievalDraft(JSON.stringify(first.retrieval_config ?? {}, null, 2));
        }
      }

      if (callsRes.ok) {
        const cJson = (await callsRes.json()) as {
          calls: CallRow[];
          documents: DocumentRow[];
          helpRequests: HelpRequestRow[];
          latencySummary: LatencySummary;
        };
        setCalls(cJson.calls);
        setDocuments(cJson.documents);
        setHelpRequests(cJson.helpRequests);
        setLatency(cJson.latencySummary);
      }
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void (async () => {
      try {
        const res = await fetch("/api/admin/login");
        const data = (await res.json()) as {
          configured: boolean;
          authenticated: boolean;
        };
        setConfigured(data.configured);
        setAuthenticated(data.authenticated);
        if (data.authenticated) {
          await loadDashboard();
        }
      } finally {
        setAuthChecked(true);
      }
    })();
  }, [loadDashboard]);

  const handleLogin = async (e: FormEvent) => {
    e.preventDefault();
    setLoginBusy(true);
    setLoginError(null);
    try {
      const res = await fetch("/api/admin/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ password }),
      });
      const data = (await res.json()) as { authenticated?: boolean; error?: string };
      if (!res.ok || !data.authenticated) {
        throw new Error(data.error || "Login failed.");
      }
      setAuthenticated(true);
      setPassword("");
      await loadDashboard();
    } catch (err) {
      setLoginError(err instanceof Error ? err.message : "Login failed.");
    } finally {
      setLoginBusy(false);
    }
  };

  const handleLogout = async () => {
    await fetch("/api/admin/logout", { method: "POST" });
    setAuthenticated(false);
  };

  const selectAgent = (agent: AgentRow) => {
    setSelectedAgentId(agent.id);
    setPromptDraft(agent.system_prompt ?? "");
    setModelDraft(JSON.stringify(agent.model_config ?? {}, null, 2));
    setRetrievalDraft(JSON.stringify(agent.retrieval_config ?? {}, null, 2));
    setSaveMessage(null);
  };

  const publishNewVersion = async () => {
    if (!selectedAgentId) return;
    setSaveMessage(null);
    try {
      const parsedModel = JSON.parse(modelDraft) as Record<string, unknown>;
      const parsedRetrieval = JSON.parse(retrievalDraft) as Record<string, unknown>;
      const res = await fetch(`/api/agents/${selectedAgentId}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          systemPrompt: promptDraft,
          modelConfig: parsedModel,
          retrievalConfig: parsedRetrieval,
        }),
      });
      const data = (await res.json()) as { version?: number; error?: string };
      if (!res.ok) {
        throw new Error(data.error || "Failed to publish new version.");
      }
      setSaveMessage(
        `Published version v${data.version}. Active sessions keep their pinned version; new sessions use v${data.version}.`,
      );
      await loadDashboard();
    } catch (err) {
      setSaveMessage(err instanceof Error ? err.message : "Invalid JSON or server error.");
    }
  };

  const attachSlug = async () => {
    if (!selectedAgentId || !slugInput.trim()) return;
    setSaveMessage(null);
    const res = await fetch(`/api/endpoints/${encodeURIComponent(slugInput.trim())}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ agentId: selectedAgentId }),
    });
    const data = (await res.json()) as { slug?: string; error?: string };
    if (!res.ok) {
      setSaveMessage(data.error || "Failed to bind slug.");
      return;
    }
    setSaveMessage(`Bound /a/${data.slug} to selected agent.`);
    await loadDashboard();
  };

  const loadCallTranscript = async (callId: string) => {
    setSelectedCallId(callId);
    const res = await fetch(`/api/calls/${callId}`);
    if (res.ok) {
      const data = (await res.json()) as { turns: TurnRow[] };
      setSelectedCallTurns(data.turns);
    }
  };

  const runRetentionCleanup = async () => {
    const res = await fetch("/api/admin/retention", { method: "POST" });
    if (res.ok) {
      const data = (await res.json()) as { deletedCalls: number; retentionDays: number };
      setSaveMessage(
        `Retention check complete: deleted ${data.deletedCalls} calls older than ${data.retentionDays} days.`,
      );
      await loadDashboard();
    }
  };

  if (!authChecked) {
    return (
      <div className="min-h-screen bg-[#FBFBFD] text-slate-600 flex items-center justify-center">
        <Loader2 className="w-6 h-6 animate-spin text-indigo-600" />
      </div>
    );
  }

  if (!authenticated) {
    return (
      <ViewTransition
        enter={{ "nav-forward": "nav-forward", "nav-back": "nav-back", default: "none" }}
        exit={{ "nav-forward": "nav-forward", "nav-back": "nav-back", default: "none" }}
        default="none"
      >
      <main className="min-h-screen bg-[#FBFBFD] text-slate-900 flex items-center justify-center px-4">
        <div className="max-w-sm w-full rounded-3xl bg-white border border-slate-200 p-7 space-y-5 shadow-xl">
          <div className="flex items-center gap-2 text-indigo-600 text-xs font-semibold uppercase tracking-wider">
            <KeyRound className="w-4 h-4" />
            Operator Login
          </div>
          <h1 className="font-display text-2xl font-semibold text-[#1E2033]">VoxCite Admin</h1>
          {!configured && (
            <p className="text-xs text-amber-700 bg-amber-50 border border-amber-200 rounded-xl p-3">
              Set <code>ADMIN_PASSWORD_HASH</code> (SHA-256 hex or{" "}
              <code>scrypt:&lt;salt&gt;:&lt;hash&gt;</code>) and{" "}
              <code>COOKIE_SECRET</code> (16+ chars) in your environment to unlock admin login.
            </p>
          )}
          <form onSubmit={(e) => void handleLogin(e)} className="space-y-3">
            <input
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="Operator password"
              required
              className="w-full rounded-xl bg-[#FBFBFD] border border-slate-200 px-3.5 py-2.5 text-sm text-[#1E2033] placeholder:text-slate-400 focus:outline-none focus:border-indigo-600"
            />
            {loginError && <p className="text-xs text-rose-700">{loginError}</p>}
            <button
              type="submit"
              disabled={loginBusy || !configured}
              className="w-full rounded-full bg-[#23253D] hover:bg-[#32354F] disabled:opacity-50 py-2.5 text-sm font-semibold text-white cursor-pointer"
            >
              {loginBusy ? "Signing in..." : "Sign In"}
            </button>
          </form>
          <div className="text-center">
            <Link href="/" transitionTypes={["nav-back"]} className="text-xs text-slate-500 hover:text-slate-800">
              ← Back to home
            </Link>
          </div>
        </div>
      </main>
      </ViewTransition>
    );
  }

  const maxBar = Math.max(1000, ...(latency?.recentE2eMs ?? [1000]));

  return (
    <div className="min-h-screen bg-[#FBFBFD] text-slate-900">
      <header className="sticky top-0 z-40 border-b border-slate-200/70 bg-white/70 px-4 py-4 backdrop-blur-md">
        <div className="max-w-6xl mx-auto flex flex-wrap items-center justify-between gap-3">
          <div>
            <h1 className="font-display text-2xl font-semibold text-[#1E2033]">VoxCite Operator Console</h1>
            <p className="text-xs text-slate-500">
              Immutable agent versions, slug routing, documents, transcripts, latency
            </p>
          </div>
          <div className="flex items-center gap-2">
            <Link
              href="/"
              transitionTypes={["nav-back"]}
              className="rounded-full bg-white border border-slate-300 hover:border-slate-500 px-3.5 py-1.5 text-xs text-slate-800"
            >
              ← Home
            </Link>
            <Link
              href="/a/academic"
              transitionTypes={["nav-forward"]}
              className="rounded-full bg-white border border-slate-300 hover:border-slate-500 px-3.5 py-1.5 text-xs text-slate-800"
            >
              Open /a/academic
            </Link>
            <button
              type="button"
              onClick={() => void loadDashboard()}
              className="inline-flex items-center gap-1.5 rounded-full bg-white border border-slate-300 px-3.5 py-1.5 text-xs text-slate-800 cursor-pointer"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} />
              Refresh
            </button>
            <button
              type="button"
              onClick={() => void handleLogout()}
              className="inline-flex items-center gap-1.5 rounded-full bg-white border border-slate-300 px-3.5 py-1.5 text-xs text-rose-700 cursor-pointer"
            >
              <LogOut className="w-3.5 h-3.5" />
              Sign Out
            </button>
          </div>
        </div>
        <div
          aria-hidden="true"
          className="mx-auto mt-4 h-px max-w-6xl bg-gradient-to-r from-transparent via-sr-indigo-400/50 to-transparent"
        />
      </header>

      <ViewTransition
        enter={{ "nav-forward": "nav-forward", "nav-back": "nav-back", default: "none" }}
        exit={{ "nav-forward": "nav-forward", "nav-back": "nav-back", default: "none" }}
        default="none"
      >
      <main className="max-w-6xl mx-auto px-4 py-6 space-y-6">
        {saveMessage && (
          <div className="rounded-xl border border-indigo-300 bg-indigo-50 px-4 py-3 text-xs text-indigo-700">
            {saveMessage}
          </div>
        )}

        {/* Latency & KPI strip */}
        <section className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <div className="rounded-2xl bg-white border border-slate-200 p-4">
            <div className="text-xs text-slate-500 flex items-center gap-1.5">
              <Activity className="w-3.5 h-3.5 text-indigo-600" />
              E2E Voice p50 / p95
            </div>
            <div className="mt-2 text-lg font-semibold text-[#1E2033]">
              {latency?.e2eP50Ms ?? "—"} ms / {latency?.e2eP95Ms ?? "—"} ms
            </div>
            <div className="text-[11px] text-slate-500 mt-1">
              Samples: {latency?.sampleCount ?? 0} turns
            </div>
          </div>

          <div className="rounded-2xl bg-white border border-slate-200 p-4">
            <div className="text-xs text-slate-500">Breakdown p50</div>
            <div className="mt-2 text-xs text-slate-800 space-y-1">
              <div>Retrieval: {latency?.retrievalP50Ms ?? "—"} ms</div>
              <div>LLM TTFT: {latency?.llmTtftP50Ms ?? "—"} ms</div>
              <div>TTS TTFB: {latency?.ttsTtfbP50Ms ?? "—"} ms</div>
            </div>
          </div>

          <div className="rounded-2xl bg-white border border-slate-200 p-4 sm:col-span-2">
            <div className="text-xs text-slate-500 mb-2">Recent Turn E2E Latency (ms)</div>
            {latency && latency.recentE2eMs.length > 0 ? (
              <div className="h-16 flex items-end gap-1">
                {latency.recentE2eMs.map((val, idx) => (
                  <div
                    key={idx}
                    title={`${val} ms`}
                    className="flex-1 bg-[#23253D]/80 rounded-t"
                    style={{ height: `${Math.max(8, Math.round((val / maxBar) * 100))}%` }}
                  />
                ))}
              </div>
            ) : (
              <p className="text-xs text-slate-500 italic py-4">
                No voice turn latency recorded yet.
              </p>
            )}
          </div>
        </section>

        {/* Agent Config + Slug Binding */}
        <section className="rounded-2xl bg-white border border-slate-200 p-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <h2 className="text-sm font-semibold text-[#1E2033] flex items-center gap-2">
              <Bot className="w-4 h-4 text-indigo-600" />
              Agent Version Config
            </h2>
            <div className="flex flex-wrap gap-2">
              {agents.map((ag) => (
                <button
                  key={ag.id}
                  type="button"
                  onClick={() => selectAgent(ag)}
                  className={`rounded-full px-3 py-1 text-xs font-medium cursor-pointer ${
                    ag.id === selectedAgentId
                      ? "bg-[#23253D] text-white"
                      : "bg-slate-100 text-slate-600"
                  }`}
                >
                  {ag.name} (v{ag.version ?? 1}) [{ag.slugs.join(", ") || "no slug"}]
                </button>
              ))}
            </div>
          </div>

          <div className="grid gap-4 lg:grid-cols-2">
            <div className="space-y-1.5">
              <label className="text-xs text-slate-500">System Prompt</label>
              <textarea
                rows={7}
                value={promptDraft}
                onChange={(e) => setPromptDraft(e.target.value)}
                className="w-full rounded-xl bg-[#FBFBFD] border border-slate-200 p-3 text-xs font-mono text-slate-800 focus:outline-none focus:border-indigo-600"
              />
            </div>
            <div className="grid gap-3">
              <div className="space-y-1">
                <label className="text-xs text-slate-500">Model Config (JSON)</label>
                <textarea
                  rows={3}
                  value={modelDraft}
                  onChange={(e) => setModelDraft(e.target.value)}
                  className="w-full rounded-xl bg-[#FBFBFD] border border-slate-200 p-2.5 text-xs font-mono text-slate-800 focus:outline-none focus:border-indigo-600"
                />
              </div>
              <div className="space-y-1">
                <label className="text-xs text-slate-500">Retrieval Config (JSON)</label>
                <textarea
                  rows={3}
                  value={retrievalDraft}
                  onChange={(e) => setRetrievalDraft(e.target.value)}
                  className="w-full rounded-xl bg-[#FBFBFD] border border-slate-200 p-2.5 text-xs font-mono text-slate-800 focus:outline-none focus:border-indigo-600"
                />
              </div>
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
            <button
              type="button"
              onClick={() => void publishNewVersion()}
              className="rounded-full bg-[#23253D] hover:bg-[#32354F] px-5 py-2 text-xs font-semibold text-white cursor-pointer"
            >
              Publish New Version
            </button>

            <div className="flex items-center gap-2">
              <Link2 className="w-3.5 h-3.5 text-slate-500" />
              <input
                type="text"
                value={slugInput}
                onChange={(e) => setSlugInput(e.target.value)}
                placeholder="slug"
                className="w-36 rounded-lg bg-[#FBFBFD] border border-slate-200 px-2.5 py-1.5 text-xs text-[#1E2033]"
              />
              <button
                type="button"
                onClick={() => void attachSlug()}
                className="rounded-full bg-slate-100 hover:bg-slate-200 border border-slate-300 px-3.5 py-1.5 text-xs font-medium text-[#1E2033] cursor-pointer"
              >
                Attach Slug
              </button>
            </div>
          </div>
        </section>

        {/* Transcripts + Viewer */}
        <section className="grid gap-4 lg:grid-cols-2">
          <div className="rounded-2xl bg-white border border-slate-200 p-5 space-y-3">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-semibold text-[#1E2033]">Recent Calls</h2>
              <button
                type="button"
                onClick={() => void runRetentionCleanup()}
                className="inline-flex items-center gap-1 text-[11px] text-slate-500 hover:text-rose-700 cursor-pointer"
              >
                <Trash2 className="w-3 h-3" />
                Purge &gt;30d
              </button>
            </div>
            <div className="space-y-2 max-h-72 overflow-y-auto">
              {calls.length === 0 ? (
                <p className="text-xs text-slate-500 italic">No calls recorded yet.</p>
              ) : (
                calls.map((c) => (
                  <button
                    key={c.id}
                    type="button"
                    onClick={() => void loadCallTranscript(c.id)}
                    className={`w-full text-left rounded-xl border p-3 text-xs transition cursor-pointer ${
                      selectedCallId === c.id
                        ? "border-indigo-500 bg-[#FBFBFD]"
                        : "border-slate-200 bg-[#FBFBFD]/50 hover:border-slate-300"
                    }`}
                  >
                    <div className="flex items-center justify-between font-medium text-slate-800">
                      <span>
                        {c.agent_name} v{c.agent_version} ({c.channel})
                      </span>
                      <span className="text-[11px] text-slate-500">{c.status}</span>
                    </div>
                    <div className="text-[11px] text-slate-500 mt-1 flex justify-between">
                      <span>{new Date(c.started_at).toLocaleString()}</span>
                      <span>{c.turn_count} turns</span>
                    </div>
                  </button>
                ))
              )}
            </div>
          </div>

          <div className="rounded-2xl bg-white border border-slate-200 p-5 space-y-3">
            <h2 className="text-sm font-semibold text-[#1E2033]">Transcript Detail</h2>
            <div className="space-y-2.5 max-h-72 overflow-y-auto">
              {!selectedCallTurns ? (
                <p className="text-xs text-slate-500 italic">
                  Select a call on the left to inspect turns and citations.
                </p>
              ) : selectedCallTurns.length === 0 ? (
                <p className="text-xs text-slate-500 italic">No turns stored for this call.</p>
              ) : (
                selectedCallTurns.map((t) => (
                  <div
                    key={t.id}
                    className="rounded-xl bg-[#FBFBFD] border border-slate-200 p-3 text-xs space-y-1"
                  >
                    <div className="flex justify-between text-[11px] text-slate-500">
                      <span className="font-semibold uppercase">
                        {t.speaker} {t.interrupted ? "(interrupted)" : ""}
                      </span>
                      {t.latency?.e2e_ms && <span>{t.latency.e2e_ms} ms</span>}
                    </div>
                    <p className="text-slate-800">{t.transcript}</p>
                    {t.citations?.sources && t.citations.sources.length > 0 && (
                      <p className="text-[11px] text-indigo-600">
                        Sources:{" "}
                        {t.citations.sources
                          .map((s) => `[${s.id}] ${s.title}${s.page ? ` p.${s.page}` : ""}`)
                          .join(", ")}
                      </p>
                    )}
                  </div>
                ))
              )}
            </div>
          </div>
        </section>

        {/* Documents & Help Requests */}
        <section className="grid gap-4 lg:grid-cols-2">
          <div className="rounded-2xl bg-white border border-slate-200 p-5 space-y-3">
            <h2 className="text-sm font-semibold text-[#1E2033] flex items-center gap-2">
              <FileText className="w-4 h-4 text-indigo-600" />
              Indexed Documents
            </h2>
            <div className="space-y-2 max-h-64 overflow-y-auto">
              {documents.map((d) => (
                <div
                  key={d.id}
                  className="rounded-xl bg-[#FBFBFD] border border-slate-200 p-3 text-xs flex items-center justify-between gap-2"
                >
                  <div className="min-w-0">
                    <a
                      href={d.official_url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="font-medium text-indigo-600 hover:underline truncate block"
                    >
                      {d.title}
                    </a>
                    <p className="text-[11px] text-slate-500">
                      {d.doc_type} · applies: {d.applies_to || "all"} · {d.chunk_count} chunks
                    </p>
                  </div>
                  <span
                    className={`rounded-full px-2 py-0.5 text-[10px] font-medium ${
                      d.status === "active"
                        ? "bg-emerald-50 text-emerald-700 border border-emerald-200"
                        : "bg-slate-100 text-slate-500"
                    }`}
                  >
                    {d.status}
                  </span>
                </div>
              ))}
            </div>
          </div>

          <div className="rounded-2xl bg-white border border-slate-200 p-5 space-y-3">
            <h2 className="text-sm font-semibold text-[#1E2033] flex items-center gap-2">
              <HelpCircle className="w-4 h-4 text-indigo-600" />
              Help Requests
            </h2>
            <div className="space-y-2 max-h-64 overflow-y-auto">
              {helpRequests.length === 0 ? (
                <p className="text-xs text-slate-500 italic">No help requests yet.</p>
              ) : (
                helpRequests.map((h) => (
                  <div
                    key={h.id}
                    className="rounded-xl bg-[#FBFBFD] border border-slate-200 p-3 text-xs space-y-1"
                  >
                    <div className="flex justify-between text-[11px] text-slate-500">
                      <span>{h.status}</span>
                      <span>{new Date(h.created_at).toLocaleString()}</span>
                    </div>
                    <p className="text-slate-800">{h.question}</p>
                    {h.contact_email && (
                      <p className="text-[11px] text-indigo-600">{h.contact_email}</p>
                    )}
                  </div>
                ))
              )}
            </div>
          </div>
        </section>

        <footer className="pb-2 text-center text-xs text-slate-400">
          Built by <strong className="text-slate-600">Swarnadip Kar</strong> · IIT
          Bhilai CSE 2027 · DUGC CSE Representative (2025–2027) ·{" "}
          <a
            href="https://github.com/Swarnadip-Kar/VoxCite"
            target="_blank"
            rel="noreferrer"
            className="font-medium text-sr-indigo-700 underline-offset-2 hover:underline"
          >
            github.com/Swarnadip-Kar/VoxCite
          </a>
        </footer>
      </main>
      </ViewTransition>
    </div>
  );
}
