import test from "node:test";
import assert from "node:assert/strict";
import {
  courseSourceContent,
  formatCredits,
  matchCourses,
  parseCourseQuery,
  type CourseRow,
} from "./courses.ts";

function row(code: string, title: string, credits: number, ltp: string, page: number): CourseRow {
  return {
    code,
    title,
    credits,
    ltp,
    page,
    docTitle: "Courses of Study",
    officialUrl: "https://www.iitbhilai.ac.in/courses.pdf",
  };
}

const CATALOGUE: CourseRow[] = [
  row("CSL100", "Introduction to Programming", 4.5, "2-1-3", 83),
  row("CSL202", "Data Structures", 4, "2-1-2", 83),
  row("CSL251", "Computer Organization & Architecture", 4, "3-0-2", 90),
  row("CSL606", "Advance Data Structure and Algorithms", 3, "3-0-0", 92),
  row("MAL504", "Data Structure", 4, "2-1-2", 170),
];

test("parseCourseQuery gates non-course questions", () => {
  assert.deepEqual(parseCourseQuery("What is the leave policy?"), { code: null, tokens: new Set() });
  assert.equal(parseCourseQuery("credits of CSL202").code, "CSL202");
});

test("data structures ranks CSL202 before CSL606 and surfaces ambiguity", () => {
  const codes = matchCourses(CATALOGUE, "how many credits is data structures?").map((c) => c.code);
  assert.ok(codes.includes("CSL202") && codes.includes("CSL606") && codes.includes("MAL504"));
  assert.ok(codes.indexOf("CSL202") < codes.indexOf("CSL606"));
});

test("advanced data structure ranks CSL606 first", () => {
  const matches = matchCourses(CATALOGUE, "What is the credit of advanced data structure course?");
  assert.equal(matches[0].code, "CSL606");
});

test("course source content names code, credits and page", () => {
  assert.equal(formatCredits(4), "4");
  assert.equal(formatCredits(4.5), "4.5");
  const content = courseSourceContent(CATALOGUE[1]);
  assert.ok(content.startsWith("[Courses of Study | CSL202 Data Structures, 4 Credits (2-1-2)]"));
  assert.match(content, /page 83/);
});
