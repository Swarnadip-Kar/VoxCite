"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import {
  BarVisualizer,
  LiveKitRoom,
  RoomAudioRenderer,
  useAudioPlayback,
  useConnectionState,
  useDataChannel,
  useLocalParticipant,
  useMediaDeviceSelect,
  useTrackVolume,
  useTranscriptions,
  useVoiceAssistant,
} from "@livekit/components-react";
import "@livekit/components-styles";
import {
  ConnectionState,
  LocalAudioTrack,
  MediaDeviceFailure,
} from "livekit-client";
import {
  Languages,
  Loader2,
  MessageSquare,
  Mic,
  MicOff,
  Phone,
  PhoneOff,
  ShieldAlert,
  Volume2,
} from "lucide-react";
import { stripCitationMarkersForSpeech, type SourceItem } from "@/lib/citations";
import { HelpRequestBox } from "./HelpRequestBox";
import { SourceCards } from "./SourceCards";
import { TextChatPanel } from "./TextChatPanel";

interface SessionCredentials {
  token: string;
  serverUrl: string;
  roomName: string;
  callId: string;
  slug: string;
}

interface VoiceSourcesPacket {
  type?: string;
  turn_seq?: number;
  sources?: SourceItem[];
  unverified?: boolean;
}

type ClientStatus = "idle" | "connecting" | "active" | "error";

const AUDIO_CAPTURE_OPTIONS = {
  echoCancellation: true,
  noiseSuppression: true,
  autoGainControl: true,
} as const;

// Values mirror STT_LANGUAGE_CHOICES in web/src/app/api/session/route.ts and agent/pipeline.py.
const STT_LANGUAGE_OPTIONS = [
  { value: "auto", label: "Auto — English + Hindi mix" },
  { value: "en-IN", label: "English (India)" },
  { value: "hi", label: "Hindi (हिन्दी)" },
  { value: "bn", label: "Bengali (বাংলা)" },
  { value: "ta", label: "Tamil (தமிழ்)" },
  { value: "te", label: "Telugu (తెలుగు)" },
  { value: "mr", label: "Marathi (मराठी)" },
] as const;

const AGENT_STATUS_LABELS: Record<string, string> = {
  disconnected: "Waking agent",
  connecting: "Connecting agent",
  "pre-connect-buffering": "Listening",
  initializing: "Waking agent",
  idle: "Ready",
  listening: "Listening",
  thinking: "Thinking",
  speaking: "Speaking — talk anytime to interrupt",
  failed: "Agent failed to join",
};

const MIC_PREFLIGHT_TIMEOUT_MS = 10_000;
const SESSION_FETCH_TIMEOUT_MS = 15_000;

function withTimeout<T>(promise: Promise<T>, ms: number, message: string): Promise<T> {
  return Promise.race([
    promise,
    new Promise<never>((_resolve, reject) =>
      setTimeout(() => reject(new Error(message)), ms),
    ),
  ]);
}

/** Stop tracks of a mic stream that resolved after its caller already timed out. */
function stopTracksIfLate(promise: Promise<MediaStream>, isSettled: () => boolean): void {
  promise.then(
    (stream) => {
      if (isSettled()) stream.getTracks().forEach((track) => track.stop());
    },
    () => undefined,
  );
}

function describeMediaFailure(failure?: MediaDeviceFailure): string {
  switch (failure) {
    case MediaDeviceFailure.PermissionDenied:
      return "Microphone permission was denied. Allow mic access in your browser settings and try again.";
    case MediaDeviceFailure.NotFound:
      return "No microphone was found on this device.";
    case MediaDeviceFailure.DeviceInUse:
      return "Your microphone is currently in use by another app.";
    default:
      return "Unable to access your microphone. Check browser permissions and HTTPS/localhost.";
  }
}

export function VoiceRoomClient({ slug }: { slug: string }) {
  const [mode, setMode] = useState<"voice" | "text">("voice");
  const [sttLanguage, setSttLanguage] = useState<string>("auto");
  const [status, setStatus] = useState<ClientStatus>("idle");
  const [session, setSession] = useState<SessionCredentials | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [offerTextChat, setOfferTextChat] = useState(false);
  const [mediaFailureMsg, setMediaFailureMsg] = useState<string | null>(null);

  const startSession = useCallback(async () => {
    setStatus("connecting");
    setErrorMessage(null);
    setOfferTextChat(false);
    setMediaFailureMsg(null);

    if (
      typeof navigator === "undefined" ||
      !navigator.mediaDevices ||
      !navigator.mediaDevices.getUserMedia
    ) {
      setStatus("error");
      setOfferTextChat(true);
      setErrorMessage(
        "Microphone access requires HTTPS or localhost. Text chat works without a microphone.",
      );
      return;
    }

    let preflightSettled = false;
    const preflightPromise = navigator.mediaDevices.getUserMedia({
      audio: AUDIO_CAPTURE_OPTIONS,
    });
    stopTracksIfLate(preflightPromise, () => preflightSettled);
    try {
      const preflightStream = await withTimeout(
        preflightPromise,
        MIC_PREFLIGHT_TIMEOUT_MS,
        "Timed out waiting for microphone permission. Look for the browser's " +
          "microphone prompt or address-bar icon and allow access for this site, " +
          "then try again. On macOS also check System Settings > Privacy & " +
          "Security > Microphone for your browser.",
      );
      preflightSettled = true;
      preflightStream.getTracks().forEach((track) => track.stop());
    } catch (err) {
      preflightSettled = true;
      setStatus("error");
      setOfferTextChat(true);
      setErrorMessage(
        err instanceof Error
          ? `Microphone error: ${err.message}. You can allow mic access or use text chat.`
          : "Microphone permission is required for voice.",
      );
      return;
    }

    const fetchController = new AbortController();
    const fetchTimer = setTimeout(
      () => fetchController.abort(),
      SESSION_FETCH_TIMEOUT_MS,
    );
    try {
      const response = await fetch("/api/session", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ slug, stt_language: sttLanguage }),
        signal: fetchController.signal,
      });

      const payload = (await response.json()) as SessionCredentials & {
        error?: string;
        offerTextChat?: boolean;
      };

      if (!response.ok || !payload.token || !payload.serverUrl) {
        setOfferTextChat(Boolean(payload.offerTextChat) || response.status === 429);
        throw new Error(
          payload.error ||
            "Unable to create voice session. Check server configuration.",
        );
      }

      setSession(payload);
      setStatus("active");
    } catch (err) {
      setSession(null);
      setStatus("error");
      setErrorMessage(
        err instanceof Error && err.name === "AbortError"
          ? "Timed out contacting the server. Is the web app running? Then try again."
          : err instanceof Error
            ? err.message
            : "Failed to start voice session.",
      );
    } finally {
      clearTimeout(fetchTimer);
    }
  }, [slug, sttLanguage]);

  const endSession = useCallback(() => {
    setSession(null);
    setStatus("idle");
    setErrorMessage(null);
    setOfferTextChat(false);
    setMediaFailureMsg(null);
  }, []);

  const switchToTextChat = useCallback(() => {
    setSession(null);
    setStatus("idle");
    setErrorMessage(null);
    setOfferTextChat(false);
    setMediaFailureMsg(null);
    setMode("text");
  }, []);

  const handleRoomError = useCallback((err: Error) => {
    setErrorMessage(err.message || "Voice connection error.");
    setOfferTextChat(true);
    setStatus("error");
    setSession(null);
  }, []);

  const handleMediaDeviceFailure = useCallback((failure?: MediaDeviceFailure) => {
    setMediaFailureMsg(describeMediaFailure(failure));
  }, []);

  return (
    <div className="relative flex min-h-screen flex-col overflow-x-clip bg-[#FBFBFD] text-slate-900">
      {/* Ambient gradient glows — same treatment as the homepage hero so the
          theme carries over to every voice-room state (idle/connecting/active) */}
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
        className="pointer-events-none absolute bottom-[-20%] left-[-10%] h-96 w-96 rounded-full opacity-25 blur-[100px]"
        style={{
          background:
            "radial-gradient(ellipse, #FBCFE8 0%, #FDE68A 45%, transparent 70%)",
        }}
      />

      {/* Header */}
      <header className="sticky top-0 z-40 border-b border-slate-200/70 bg-white/70 backdrop-blur-md">
        <div className="mx-auto flex max-w-4xl items-center justify-between px-4 py-3.5">
          <Link
            href="/"
            transitionTypes={["nav-back"]}
            aria-label="VoxCite home"
            className="flex items-center gap-3 rounded-xl outline-none transition hover:opacity-80 focus-visible:ring-2 focus-visible:ring-indigo-500"
          >
            <span className="flex h-9 w-9 items-center justify-center rounded-xl bg-[linear-gradient(to_bottom,#3A3F5C,#1E2033)] shadow-md shadow-indigo-900/20">
              <Mic className="h-[18px] w-[18px] text-white" />
            </span>
            <div>
              <h1 className="font-display text-xl font-semibold tracking-tight text-[#1E2033]">
                VoxCite
              </h1>
              <p className="text-xs text-slate-500">
                Academic Assistant · <span className="font-mono">/a/{slug}</span>
              </p>
            </div>
          </Link>
          <span className="inline-flex items-center gap-1.5 rounded-full bg-white border border-slate-300 px-2.5 py-1 text-[11px] font-medium text-slate-600">
            <span
              className={`h-2 w-2 rounded-full ${
                status === "active"
                  ? "bg-emerald-400 animate-pulse"
                  : status === "connecting"
                    ? "bg-amber-400 animate-pulse"
                    : status === "error"
                      ? "bg-rose-500"
                      : "bg-slate-500"
              }`}
            />
            {status === "active"
              ? "Live"
              : status === "connecting"
                ? "Starting"
                : status === "error"
                  ? "Error"
                  : "Standby"}
          </span>
        </div>
      </header>

      {/* Main */}
      <main className="flex-1 flex flex-col max-w-4xl w-full mx-auto px-4 py-5 gap-4">
        {/* Voice / Text mode switcher */}
        <div className="inline-grid grid-cols-2 rounded-full bg-white border border-slate-200 p-1 self-center w-full max-w-xs">
          <button
            type="button"
            onClick={() => setMode("voice")}
            className={`inline-flex items-center justify-center gap-1.5 rounded-full py-2 text-xs font-semibold transition cursor-pointer ${
              mode === "voice"
                ? "bg-[#23253D] text-white shadow"
                : "text-slate-500 hover:text-slate-800"
            }`}
          >
            <Mic className="w-3.5 h-3.5" />
            Voice
          </button>
          <button
            type="button"
            onClick={switchToTextChat}
            className={`inline-flex items-center justify-center gap-1.5 rounded-full py-2 text-xs font-semibold transition cursor-pointer ${
              mode === "text"
                ? "bg-[#23253D] text-white shadow"
                : "text-slate-500 hover:text-slate-800"
            }`}
          >
            <MessageSquare className="w-3.5 h-3.5" />
            Text Chat
          </button>
        </div>

        {/* Spoken-language switch (applies to the next voice call) */}
        {mode === "voice" && (status === "idle" || status === "error") && (
          <div className="self-center w-full max-w-xs">
            <label
              htmlFor="stt-language"
              className="flex items-center gap-1.5 text-xs font-medium text-slate-600 mb-1.5"
            >
              <Languages className="w-3.5 h-3.5" />
              I will speak in
            </label>
            <select
              id="stt-language"
              value={sttLanguage}
              onChange={(event) => setSttLanguage(event.target.value)}
              className="w-full rounded-xl bg-white border border-slate-300 px-3 py-2.5 text-sm text-slate-900 cursor-pointer"
            >
              {STT_LANGUAGE_OPTIONS.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
            <p className="text-[11px] text-slate-500 mt-1.5">
              Replies spoken in your selected language.
            </p>
          </div>
        )}

        {mode === "text" && <TextChatPanel slug={slug} />}

        {mode === "voice" && status === "idle" && (
          <div className="flex-1 flex flex-col items-center justify-center text-center gap-6 py-10">
            <div className="w-24 h-24 rounded-full bg-indigo-50 border border-indigo-200 flex items-center justify-center">
              <Mic className="w-10 h-10 text-indigo-600" />
            </div>
            <div className="space-y-2 max-w-md">
              <h2 className="font-display text-2xl font-semibold text-[#1E2033]">
                Ready for Voice Conversation
              </h2>
              <p className="text-sm text-slate-500">
                Tap Start Voice Call to talk. Cited official pages appear live on
                screen, and you can interrupt anytime.
              </p>
            </div>
            <button
              type="button"
              onClick={() => void startSession()}
              className="inline-flex items-center justify-center gap-2.5 rounded-full bg-[#23253D] hover:bg-[#32354F] active:scale-[0.98] transition px-8 py-4 text-base font-semibold text-white shadow-lg shadow-indigo-900/20 w-full max-w-xs cursor-pointer"
            >
              <Phone className="w-5 h-5" />
              Start Voice Call
            </button>
          </div>
        )}

        {mode === "voice" && status === "connecting" && (
          <div className="flex-1 flex flex-col items-center justify-center py-12">
            <div className="rounded-2xl bg-white/75 border border-slate-200 px-8 py-10 flex flex-col items-center text-center gap-4 shadow-sm">
              <div className="w-24 h-24 rounded-full bg-indigo-50 border border-indigo-200 flex items-center justify-center">
                <Loader2 className="w-10 h-10 text-indigo-600 animate-spin" />
              </div>
              <p className="text-sm text-slate-600">
                Connecting to voice room...
              </p>
              <p className="text-xs text-slate-500 max-w-xs">
                If this stays for more than a few seconds, check for a
                microphone permission prompt from your browser.
              </p>
            </div>
          </div>
        )}

        {mode === "voice" && status === "error" && (
          <div className="flex-1 flex flex-col items-center justify-center text-center gap-5 py-10">
            <div className="rounded-xl border border-rose-200 bg-rose-50 p-5 max-w-md w-full space-y-2">
              <p className="text-sm font-medium text-rose-200">
                Voice session unavailable
              </p>
              <p className="text-xs text-rose-700/90 break-words">
                {errorMessage || "Unknown error occurred."}
              </p>
            </div>
            <div className="flex flex-wrap items-center justify-center gap-3">
              <button
                type="button"
                onClick={() => void startSession()}
                className="inline-flex items-center justify-center gap-2 rounded-full bg-[#23253D] hover:bg-[#32354F] px-6 py-3 text-sm font-semibold text-white cursor-pointer"
              >
                <Phone className="w-4 h-4" />
                Try Again
              </button>
              {offerTextChat && (
                <button
                  type="button"
                  onClick={switchToTextChat}
                  className="inline-flex items-center justify-center gap-2 rounded-full bg-slate-100 hover:bg-slate-200 border border-slate-300 px-6 py-3 text-sm font-semibold text-[#1E2033] cursor-pointer"
                >
                  <MessageSquare className="w-4 h-4" />
                  Switch to Text Chat
                </button>
              )}
            </div>
          </div>
        )}

        {mode === "voice" && status === "active" && session && (
          <LiveKitRoom
            token={session.token}
            serverUrl={session.serverUrl}
            connect={true}
            audio={AUDIO_CAPTURE_OPTIONS}
            video={false}
            onDisconnected={endSession}
            onError={handleRoomError}
            onMediaDeviceFailure={handleMediaDeviceFailure}
            className="flex-1 flex flex-col gap-4"
          >
            <ActiveVoiceStage
              onHangUp={endSession}
              onSwitchToText={switchToTextChat}
              callId={session.callId}
              mediaFailureMsg={mediaFailureMsg}
              clearMediaFailure={() => setMediaFailureMsg(null)}
            />
            <RoomAudioRenderer />
          </LiveKitRoom>
        )}
      </main>

      <footer className="relative z-10 px-4 pb-7 pt-2">
        <div className="mx-auto max-w-4xl border-t border-slate-200/70 pt-4 text-center">
          <p className="text-xs text-slate-500">
            Built by{" "}
            <strong className="font-semibold text-slate-700">Swarnadip Kar</strong> ·
            IIT Bhilai CSE 2027 · DUGC CSE Representative (2025–2027) ·{" "}
            <a
              href="https://github.com/Swarnadip-Kar/VoxCite"
              target="_blank"
              rel="noreferrer"
              className="font-medium text-sr-indigo-700 underline-offset-2 hover:underline"
            >
              GitHub
            </a>
          </p>
          <p className="mt-1.5 text-[11px] leading-relaxed text-slate-400">
            Answers are grounded in official academic documents — the agent searches
            and cites sources wherever possible. Please verify important dates and
            rules from the cited documents.
          </p>
        </div>
      </footer>
    </div>
  );
}

function ActiveVoiceStage({
  onHangUp,
  onSwitchToText,
  callId,
  mediaFailureMsg,
  clearMediaFailure,
}: {
  onHangUp: () => void;
  onSwitchToText: () => void;
  callId: string;
  mediaFailureMsg: string | null;
  clearMediaFailure: () => void;
}) {
  const connectionState = useConnectionState();
  const { state: agentState, audioTrack } = useVoiceAssistant();
  const {
    localParticipant,
    isMicrophoneEnabled,
    microphoneTrack,
    lastMicrophoneError,
  } = useLocalParticipant();
  const { canPlayAudio, startAudio } = useAudioPlayback();
  const transcriptions = useTranscriptions();
  const micVolume = useTrackVolume(
    microphoneTrack?.track as LocalAudioTrack | undefined,
  );
  const { devices, activeDeviceId, setActiveMediaDevice } =
    useMediaDeviceSelect({ kind: "audioinput" });

  const [waitingSeconds, setWaitingSeconds] = useState(0);
  const [micBusy, setMicBusy] = useState(false);
  const [micActionError, setMicActionError] = useState<string | null>(null);
  const [latestSources, setLatestSources] = useState<SourceItem[]>([]);
  const [sourcesUnverified, setSourcesUnverified] = useState(false);
  const transcriptEndRef = useRef<HTMLDivElement | null>(null);

  useDataChannel("voxcite.sources", (msg) => {
    try {
      const text = new TextDecoder().decode(msg.payload);
      const packet = JSON.parse(text) as VoiceSourcesPacket;
      if (packet.type === "sources") {
        setLatestSources(Array.isArray(packet.sources) ? packet.sources : []);
        setSourcesUnverified(Boolean(packet.unverified));
      }
    } catch {
      // ignore non-JSON data channel payloads
    }
  });

  const isAgentWaiting =
    connectionState === ConnectionState.Connected &&
    (agentState === "disconnected" ||
      agentState === "connecting" ||
      agentState === "initializing");

  useEffect(() => {
    if (!isAgentWaiting) return;
    const startedAt = Date.now();
    const timer = window.setInterval(() => {
      setWaitingSeconds(Math.floor((Date.now() - startedAt) / 1000));
    }, 1000);
    return () => window.clearInterval(timer);
  }, [isAgentWaiting]);

  const displayedWaitSeconds = isAgentWaiting ? waitingSeconds : 0;

  const sortedTranscripts = useMemo(() => {
    return [...transcriptions]
      .filter((t) => t.text.trim().length > 0)
      .sort((a, b) => a.streamInfo.timestamp - b.streamInfo.timestamp);
  }, [transcriptions]);

  useEffect(() => {
    transcriptEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [sortedTranscripts.length]);

  const toggleMic = async () => {
    if (!localParticipant || micBusy) return;
    setMicBusy(true);
    setMicActionError(null);
    clearMediaFailure();
    try {
      await localParticipant.setMicrophoneEnabled(
        !isMicrophoneEnabled,
        AUDIO_CAPTURE_OPTIONS,
      );
    } catch (err) {
      setMicActionError(
        err instanceof Error ? err.message : "Failed to toggle microphone.",
      );
    } finally {
      setMicBusy(false);
    }
  };

  const micErrorToShow =
    micActionError || mediaFailureMsg || lastMicrophoneError?.message || null;
  const micPercent = isMicrophoneEnabled
    ? Math.min(100, Math.round(micVolume * 220))
    : 0;

  const statusText =
    connectionState !== ConnectionState.Connected
      ? "Connecting WebRTC..."
      : AGENT_STATUS_LABELS[agentState] || agentState;

  return (
    <>
      {!canPlayAudio && (
        <button
          type="button"
          onClick={() => void startAudio()}
          className="flex items-center justify-center gap-2 rounded-xl bg-amber-600 hover:bg-amber-500 px-4 py-3 text-sm font-semibold text-[#1E2033] shadow cursor-pointer"
        >
          <Volume2 className="w-4 h-4" />
          Tap to Enable Audio Playback
        </button>
      )}

      {micErrorToShow && (
        <div className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-xs text-rose-200 flex items-center justify-between gap-3">
          <span>{micErrorToShow}</span>
          <button
            type="button"
            onClick={() => void toggleMic()}
            className="shrink-0 rounded-lg bg-rose-700 hover:bg-rose-600 px-3 py-1.5 font-semibold text-[#1E2033] cursor-pointer"
          >
            Retry Mic
          </button>
        </div>
      )}

      <section className="rounded-2xl bg-white/90 border border-slate-200 p-5 flex flex-col items-center gap-4">
        <div className="flex items-center gap-2 text-xs font-medium uppercase tracking-wider text-slate-600">
          <span
            className={`h-2.5 w-2.5 rounded-full ${
              agentState === "speaking"
                ? "bg-indigo-400 animate-ping"
                : agentState === "listening"
                  ? "bg-emerald-400"
                  : agentState === "thinking"
                    ? "bg-amber-400 animate-pulse"
                    : "bg-slate-500"
            }`}
          />
          <span>{statusText}</span>
        </div>

        <div className="h-20 w-full flex items-center justify-center">
          <BarVisualizer
            state={agentState}
            trackRef={audioTrack}
            barCount={7}
            options={{ minHeight: 16 }}
            className="w-full max-w-xs h-16"
          />
        </div>

        {isAgentWaiting && displayedWaitSeconds >= 6 && (
          <div className="flex flex-col items-center gap-2 text-center">
            <p className="text-xs text-amber-700/90 max-w-sm">
              {displayedWaitSeconds < 30
                ? `Waking voice agent (${displayedWaitSeconds}s)... Free-tier cold starts can take 10–20 seconds.`
                : `Voice agent is still waking (${displayedWaitSeconds}s). You can switch to instant text chat instead.`}
            </p>
            {displayedWaitSeconds >= 30 && (
              <button
                type="button"
                onClick={onSwitchToText}
                className="inline-flex items-center gap-1.5 rounded-full bg-slate-100 hover:bg-slate-200 border border-slate-300 px-4 py-1.5 text-xs font-semibold text-[#1E2033] cursor-pointer"
              >
                <MessageSquare className="w-3.5 h-3.5" />
                Switch to Text Chat
              </button>
            )}
          </div>
        )}

        <div className="w-full max-w-sm space-y-2 pt-1">
          <div className="flex items-center justify-between text-[11px] text-slate-500">
            <span>
              Mic input:{" "}
              {isMicrophoneEnabled
                ? microphoneTrack?.track
                  ? "Active"
                  : "Initializing..."
                : "Off"}
            </span>
            <span>{micPercent}%</span>
          </div>
          <div className="h-1.5 w-full rounded-full bg-slate-100 overflow-hidden">
            <div
              className="h-full bg-emerald-400 transition-all duration-75"
              style={{ width: `${micPercent}%` }}
            />
          </div>
          {devices.length > 0 && (
            <select
              aria-label="Select microphone"
              value={activeDeviceId}
              onChange={(e) => void setActiveMediaDevice(e.target.value)}
              className="w-full rounded-lg bg-[#FBFBFD] border border-slate-200 px-2.5 py-1.5 text-xs text-slate-600 focus:outline-none focus:border-indigo-600"
            >
              {devices.map((d, idx) => (
                <option key={d.deviceId || idx} value={d.deviceId}>
                  {d.label || `Microphone ${idx + 1}`}
                </option>
              ))}
            </select>
          )}
        </div>

        <div className="flex items-center justify-center gap-4 w-full pt-1">
          <button
            type="button"
            onClick={() => void toggleMic()}
            disabled={micBusy}
            aria-label={
              isMicrophoneEnabled ? "Mute microphone" : "Unmute microphone"
            }
            className={`flex-1 max-w-[160px] inline-flex items-center justify-center gap-2 rounded-full py-3.5 px-5 text-sm font-semibold transition cursor-pointer ${
              isMicrophoneEnabled
                ? "bg-slate-100 hover:bg-slate-200 text-[#1E2033] border border-slate-300"
                : "bg-amber-600 hover:bg-amber-500 text-[#1E2033]"
            }`}
          >
            {isMicrophoneEnabled ? (
              <>
                <Mic className="w-4 h-4" />
                Mic On
              </>
            ) : (
              <>
                <MicOff className="w-4 h-4" />
                Muted
              </>
            )}
          </button>

          <button
            type="button"
            onClick={onHangUp}
            className="flex-1 max-w-[160px] inline-flex items-center justify-center gap-2 rounded-full bg-rose-600 hover:bg-rose-500 py-3.5 px-5 text-sm font-semibold text-[#1E2033] transition cursor-pointer"
          >
            <PhoneOff className="w-4 h-4" />
            End Call
          </button>
        </div>
      </section>

      {/* Sources & verification status for the latest spoken turn */}
      {(latestSources.length > 0 || sourcesUnverified) && (
        <section className="rounded-2xl bg-white/75 border border-slate-200 p-4 space-y-2">
          <div className="flex items-center justify-between">
            <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-500">
              Cited Sources
            </h2>
            {sourcesUnverified && (
              <span className="inline-flex items-center gap-1 rounded-full bg-amber-100 border border-amber-300 px-3 py-1 text-xs font-semibold text-amber-900">
                <ShieldAlert className="w-3 h-3" />
                Unverified — verify with official manual
              </span>
            )}
          </div>
          <SourceCards sources={latestSources} />
        </section>
      )}

      {/* Live captions */}
      <section className="flex-1 min-h-[180px] max-h-[34vh] rounded-2xl bg-white/60 border border-slate-200 p-4 flex flex-col">
        <div className="flex items-center justify-between pb-2 mb-2 border-b border-slate-200">
          <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-500">
            Live Captions
          </h2>
          <span className="text-[11px] font-mono text-slate-500">
            {callId.slice(0, 8)}
          </span>
        </div>

        <div className="flex-1 overflow-y-auto space-y-2.5 pr-1">
          {sortedTranscripts.length === 0 ? (
            <p className="text-xs text-slate-500 italic py-4 text-center">
              Captions will appear here once you or the assistant starts
              speaking.
            </p>
          ) : (
            sortedTranscripts.map((item) => {
              const isUser =
                item.participantInfo.identity === localParticipant?.identity;
              const displayText = isUser
                ? item.text
                : stripCitationMarkersForSpeech(item.text);
              return (
                <div
                  key={item.streamInfo.id}
                  className={`flex flex-col ${
                    isUser ? "items-end" : "items-start"
                  }`}
                >
                  <span className="text-[10px] font-medium text-slate-500 mb-0.5 px-1">
                    {isUser ? "You" : "Assistant"}
                  </span>
                  <div
                    className={`rounded-2xl px-3.5 py-2 text-sm max-w-[85%] leading-relaxed ${
                      isUser
                        ? "bg-[#23253D]/80 text-white"
                        : "bg-slate-100 text-slate-900"
                    }`}
                  >
                    {displayText}
                  </div>
                </div>
              );
            })
          )}
          <div ref={transcriptEndRef} />
        </div>
      </section>

      <HelpRequestBox callId={callId} />
    </>
  );
}
