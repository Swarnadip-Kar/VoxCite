import test from "node:test";
import assert from "node:assert/strict";
import { expandSearchSynonyms, normalizeSttConfusions } from "./searchSynonyms.ts";

test("normalizeSttConfusions repairs live-transcript misses", () => {
  assert.equal(
    normalizeSttConfusions("Can you tell me about the leaf policy of IIT Bhilai?"),
    "Can you tell me about the leave policy of IIT Bhilai?",
  );
  assert.equal(
    normalizeSttConfusions("I think there is a data structure credit score for UGBTEC students"),
    "I think there is a data structure credits for UG BTech students",
  );
  assert.equal(
    normalizeSttConfusions("Expand on the courses for the UG b tech student in CSC department"),
    "Expand on the courses for the UG BTech student in CSE department",
  );
  assert.equal(
    normalizeSttConfusions("how many credit scores is data structures?"),
    "how many credits is data structures?",
  );
  assert.equal(normalizeSttConfusions("U.G. B.Tech curriculum"), "UG BTech curriculum");
  assert.equal(normalizeSttConfusions("NCSC curriculum"), "CSE curriculum");
});

test("normalizeSttConfusions leaves correct text alone", () => {
  for (const text of [
    "a green leaf fell",
    "hostel mess menu",
    "How many credits is CSE data structures?",
    "when is the puja vacation",
    "what is the use case for CSE electives",
    "UG manual rules for BTech",
  ]) {
    assert.equal(normalizeSttConfusions(text), text);
  }
});

test("bare score pulls in credit terms, grade scores do not", () => {
  assert.match(expandSearchSynonyms("data structure score for btech"), /credits course/);
  assert.doesNotMatch(expandSearchSynonyms("minimum cgpa score for btech"), /credits course/);
  assert.doesNotMatch(expandSearchSynonyms("what is the exam score cutoff"), /credits course/);
  assert.equal(expandSearchSynonyms("hostel mess menu"), "hostel mess menu");
});
