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
};

export function expandSearchSynonyms(text: string): string {
  const extra = Object.entries(HOLIDAY_SYNONYMS)
    .filter(([term]) => new RegExp(`\\b${term}\\b`, "i").test(text))
    .map(([, synonyms]) => synonyms);
  return extra.length > 0 ? `${text} ${extra.join(" ")}` : text;
}
