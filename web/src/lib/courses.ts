// Structured course-catalogue matching; mirror of agent/courses.py.
// Pure functions only (no imports) so node:test can load this module the
// same way as searchSynonyms.ts; the DB fetch lives in retrieval.ts.
// Course credits are code-verified rows (migration 012), injected as cited
// sources ahead of chunk retrieval so a near-match course cannot silently win.

export interface CourseRow {
  code: string;
  title: string;
  credits: number;
  ltp: string;
  page: number | null;
  docTitle: string;
  officialUrl: string;
}

const COURSE_CODE_RE = /\b([A-Z]{2,4}\d{3})\b/i;
const CREDIT_WORD_RE = /\bcredits?\b/i;
const COURSE_WORD_RE = /\bcourses?\b/i;

const QUERY_STOPWORDS = new Set(
  "a an the is are was were what who when where why how many much for of in on at to "
    .concat(
      "and or do does can could please tell me about i am my it its this that be will would ",
    )
    .concat(
      "know want need get give there with from by as student students ug btech mtech pg ",
    )
    .concat(
      "credit credits course courses coursecode score scores points marks value worth ",
    )
    .concat("carries carry have has had")
    .split(/\s+/),
);

function stem(token: string): string {
  if (token === "advanced") return "advance";
  if (token === "organisation") return "organization";
  if (token === "programme") return "program";
  if (token.length > 4 && token.endsWith("ies")) return `${token.slice(0, -3)}y`;
  if (token.length > 3 && token.endsWith("s") && !token.endsWith("ss")) return token.slice(0, -1);
  return token;
}

function tokens(text: string): string[] {
  return (text.toLowerCase().match(/[a-z0-9]+/g) ?? []).map(stem);
}

export function parseCourseQuery(text: string): { code: string | null; tokens: Set<string> } {
  const codeMatch = text.match(COURSE_CODE_RE);
  if (!codeMatch && !CREDIT_WORD_RE.test(text) && !COURSE_WORD_RE.test(text)) {
    return { code: null, tokens: new Set() };
  }
  const content = new Set(tokens(text).filter((t) => !QUERY_STOPWORDS.has(t)));
  const code = codeMatch ? codeMatch[1].toUpperCase() : null;
  if (code) content.delete(code.toLowerCase());
  return { code, tokens: content };
}

export function scoreCourse(course: CourseRow, code: string | null, queryTokens: Set<string>): number {
  if (code && course.code.toUpperCase() === code) return 100;
  const titleTokens = new Set(tokens(course.title).filter((t) => !QUERY_STOPWORDS.has(t)));
  if (titleTokens.size === 0 || queryTokens.size === 0) return 0;
  let overlap = 0;
  for (const t of titleTokens) if (queryTokens.has(t)) overlap += 1;
  if (overlap === 0) return 0;
  const precision = overlap / titleTokens.size;
  const recall = overlap / queryTokens.size;
  // Symmetric coverage (mirror of agent/courses.py): longer exact asks
  // outrank shorter subset titles; exact titles outrank partial coverage.
  let score = 50 * (precision + recall);
  const titleIsQuery =
    titleTokens.size === queryTokens.size && [...titleTokens].every((t) => queryTokens.has(t));
  if (titleIsQuery) score += 20;
  return score;
}

export function matchCourses(courses: CourseRow[], text: string, limit = 5): CourseRow[] {
  const { code, tokens: queryTokens } = parseCourseQuery(text);
  if (!code && queryTokens.size === 0) return [];
  return courses
    .map((course) => ({ course, score: scoreCourse(course, code, queryTokens) }))
    .filter(({ score }) => score >= 50)
    .sort((a, b) => b.score - a.score || a.course.code.localeCompare(b.course.code))
    .slice(0, limit)
    .map(({ course }) => course);
}

export function formatCredits(credits: number): string {
  return Number.isInteger(credits) ? String(credits) : String(credits);
}

export function courseSourceContent(course: CourseRow): string {
  const credits = formatCredits(course.credits);
  return (
    `[${course.docTitle} | ${course.code} ${course.title}, ${credits} Credits (${course.ltp})]\n` +
    `${course.code} ${course.title} carries ${credits} Credits (L-T-P ${course.ltp}). ` +
    `Course catalogue row, page ${course.page}.`
  );
}


