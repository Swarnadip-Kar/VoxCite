import test from "node:test";
import assert from "node:assert/strict";
import {
  buildSourceUrl,
  isNotFoundRefusal,
  isRefusalOrClarification,
  parseCitationMarkers,
  stripCitationMarkersForSpeech,
  type SourceItem,
} from "./citations.ts";

const SAMPLE_SOURCES: SourceItem[] = [
  {
    id: "S1",
    title: "UG Manual",
    page: 12,
    url: "https://www.iitbhilai.ac.in/index.php?pid=ug_manual#page=12",
    snippet: "Minimum CGPA for BTech degree is 4.5.",
  },
  {
    id: "S2",
    title: "CCPS Placement & Internship Page",
    page: null,
    url: "https://www.iitbhilai.ac.in/index.php?pid=placement",
    snippet: "Six month internship window.",
  },
];

test("buildSourceUrl appends #page= only when page is present", () => {
  assert.equal(
    buildSourceUrl("https://example.edu/manual", 12),
    "https://example.edu/manual#page=12",
  );
  assert.equal(
    buildSourceUrl("https://example.edu/page", null),
    "https://example.edu/page",
  );
});

test("parseCitationMarkers keeps supplied markers and strips unsupplied ones", () => {
  const result = parseCitationMarkers(
    "Minimum CGPA is 4.5 [S1]. Also check [S9] for details.",
    SAMPLE_SOURCES,
  );
  assert.equal(result.hasValidCitation, true);
  assert.equal(result.citedSources.length, 1);
  assert.equal(result.citedSources[0].id, "S1");
  assert.equal(
    result.cleanedText,
    "Minimum CGPA is 4.5 [S1]. Also check for details.",
  );
});

test("parseCitationMarkers detects missing valid citations", () => {
  const result = parseCitationMarkers("Minimum CGPA is 4.5 [S4].", SAMPLE_SOURCES);
  assert.equal(result.hasValidCitation, false);
  assert.equal(result.citedSources.length, 0);
});

test("stripCitationMarkersForSpeech removes markers cleanly", () => {
  assert.equal(
    stripCitationMarkersForSpeech("Minimum CGPA is 4.5 [S1]."),
    "Minimum CGPA is 4.5.",
  );
});

test("parseCitationMarkers normalizes spaced, zero-width, lenticular, and grouped markers", () => {
  const result = parseCitationMarkers(
    "CGPA is 4.5\u202f[\u200bS1]. See also 【 S1 , S2 , S8 】.",
    SAMPLE_SOURCES,
  );
  assert.equal(result.hasValidCitation, true);
  assert.deepEqual(
    result.citedSources.map((s) => s.id),
    ["S1", "S2"],
  );
  assert.equal(
    result.cleanedText,
    "CGPA is 4.5 [S1]. See also [S1] [S2].",
  );
  assert.equal(
    stripCitationMarkersForSpeech("CGPA is 4.5 [ S1 , S2 ]."),
    "CGPA is 4.5.",
  );
});

test("parseCitationMarkers accepts translated marker prefixes", () => {
  // Hindi replies may translate the marker word ("[स्रोत S1]"); it must
  // still parse as S1 instead of leaking through as unverified raw text.
  const result = parseCitationMarkers("छुट्टी नीति [स्रोत S1] में है।", SAMPLE_SOURCES);
  assert.equal(result.hasValidCitation, true);
  assert.equal(result.citedSources[0].id, "S1");
  assert.equal(result.cleanedText, "छुट्टी नीति [S1] में है।");
  assert.equal(stripCitationMarkersForSpeech("Leave policy [source S1]."), "Leave policy.");
});

test("isRefusalOrClarification detects safe refusals", () => {
  assert.equal(
    isRefusalOrClarification("I could not find that in the documents."),
    true,
  );
  assert.equal(
    isNotFoundRefusal("I could not find that in the documents [S1]."),
    true,
  );
  assert.equal(
    isNotFoundRefusal("Which admission batch are you in?"),
    false,
  );
  assert.equal(
    isRefusalOrClarification("Minimum CGPA is 4.5."),
    false,
  );
});
