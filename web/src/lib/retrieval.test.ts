import test from "node:test";
import assert from "node:assert/strict";
import { expandSearchSynonyms } from "./searchSynonyms.ts";

test("expandSearchSynonyms bridges colloquial holiday names to document terms", () => {
  // Reported live miss: corpus says "Dussehra / Vijaya Dashmi" inside the
  // Mid-Semester break; users ask for "Puja vacation".
  const expanded = expandSearchSynonyms("when is puja vacation starting for 2026-27");
  assert.match(expanded, /puja vacation/);
  assert.match(expanded, /dussehra/);
  assert.match(expanded, /vijaya dashami/);
  assert.match(expanded, /mid-semester break/);
  assert.equal(expandSearchSynonyms("minimum cgpa for btech"), "minimum cgpa for btech");
});
