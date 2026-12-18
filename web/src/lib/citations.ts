export interface SourceItem {
  id: string;
  title: string;
  page: number | null;
  url: string;
  snippet: string;
}

export interface CitationParseResult {
  cleanedText: string;
  citedSources: SourceItem[];
  hasValidCitation: boolean;
}

const ZERO_WIDTH_RE = /[\u200B-\u200D\u2060\uFEFF]/g;
// Also accepts translated/wordy variants from non-English replies
// ("[स्रोत S1]", "[source S1]") so they parse as citations, not raw text.
const MARKER_GROUP_RE = /\[\s*(?:[^\[\]\d]{0,24}?\s+)?(S\d+(?:\s*,\s*S\d+)*)\s*\]/g;

function normalizeModelText(text: string): string {
  return text
    .replace(ZERO_WIDTH_RE, "")
    .replace(/[\u00A0\u202F]/g, " ")
    .replace(/[【［]/g, "[")
    .replace(/[】］]/g, "]");
}

export const NOT_FOUND_REPLY =
  "I could not find that in the official documents I have indexed. If you'd like, I can help create a help request for the academic office (doaa@iitbhilai.ac.in).";

export function buildSourceUrl(officialUrl: string, page: number | null): string {
  if (page !== null && Number.isFinite(page) && page > 0) {
    return `${officialUrl}#page=${page}`;
  }
  return officialUrl;
}

export function isNotFoundRefusal(text: string): boolean {
  const lower = text.toLowerCase();
  return (
    lower.includes("could not find") ||
    lower.includes("couldn't find") ||
    lower.includes("couldn’t find") ||
    lower.includes("not found in") ||
    lower.includes("do not have") ||
    lower.includes("don't have") ||
    lower.includes("don’t have")
  );
}

export function isRefusalOrClarification(text: string): boolean {
  const lower = text.toLowerCase();
  return (
    isNotFoundRefusal(text) ||
    lower.includes("admission batch") ||
    lower.includes("academic year") ||
    lower.includes("which batch") ||
    lower.includes("help request")
  );
}

export function parseCitationMarkers(
  answerText: string,
  suppliedSources: SourceItem[],
): CitationParseResult {
  const byId = new Map(suppliedSources.map((s) => [s.id, s]));
  const seen = new Set<string>();
  const citedSources: SourceItem[] = [];

  const cleanedText = normalizeModelText(answerText)
    .replace(MARKER_GROUP_RE, (_fullMatch, inner: string) => {
      const ids = inner
        .split(",")
        .map((part) => part.trim())
        .filter((id) => /^S\d+$/.test(id));
      const kept: string[] = [];
      for (const id of ids) {
        const source = byId.get(id);
        if (!source) continue;
        if (!seen.has(id)) {
          seen.add(id);
          citedSources.push(source);
        }
        kept.push(`[${id}]`);
      }
      return kept.join(" ");
    })
    .replace(/\s+([.,;!?])/g, "$1")
    .replace(/[ \t]{2,}/g, " ")
    .trim();

  return {
    cleanedText,
    citedSources,
    hasValidCitation: citedSources.length > 0,
  };
}

export function stripCitationMarkersForSpeech(text: string): string {
  return normalizeModelText(text)
    .replace(MARKER_GROUP_RE, "")
    .replace(/\s+([.,;!?])/g, "$1")
    .replace(/\s{2,}/g, " ")
    .trim();
}
