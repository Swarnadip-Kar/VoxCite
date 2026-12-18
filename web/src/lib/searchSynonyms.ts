// Mirror of agent/retrieval.py: colloquial festival names ("Puja vacation")
// don't appear verbatim in official documents ("Dussehra / Vijaya Dashmi",
// "Mid-Semester break"), so expand the SEARCH text only (never displayed text)
// so FTS can match and the query embedding points at the holiday-list chunks.
const HOLIDAY_SYNONYMS: Record<string, string> = {
  puja: "durga puja dussehra vijaya dashami mid-semester break",
  dussehra: "vijaya dashami puja mid-semester break",
  dussehara: "vijaya dashami puja mid-semester break",
  deepavali: "diwali",
  diwali: "deepavali",
  eid: "id-ul-fitr id-ul-zuha bakrid",
  bakrid: "eid id-ul-zuha",
  midsem: "mid-semester examinations break",
  endsem: "end-semester examinations",
  "end-sem": "end-semester examinations",
  "mid-sem": "mid-semester break examinations",
  "winter break": "inter-semester break vacation",
  "winter vacation": "inter-semester break vacation",
  "summer break": "inter-semester vacation summer break",
  "summer vacation": "inter-semester vacation summer",
  "christmas break": "christmas vacation inter-semester break",
  // Bare "vacation(s)" never appears as such in the calendar/UG Manual §2.5.2,
  // which say "Mid-semester break" / "inter-semester break (vacation)" — and
  // per-holiday chunks otherwise crowd out the chunk that actually answers
  // "what are the vacations called" (18 Dec 2026 eval q52).
  vacation: "mid-semester break inter-semester vacation intra-semester break",
  vacations: "mid-semester break inter-semester vacation intra-semester break",
};

export function expandSearchSynonyms(text: string): string {
  const extra = Object.entries(HOLIDAY_SYNONYMS)
    .filter(([term]) => new RegExp(`\\b${term}\\b`, "i").test(text))
    .map(([, synonyms]) => synonyms);
  return extra.length > 0 ? `${text} ${extra.join(" ")}` : text;
}
