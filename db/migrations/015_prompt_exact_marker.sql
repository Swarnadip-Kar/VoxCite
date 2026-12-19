-- Require exact S-number citation markers in the active voice prompt.
-- Live failure 19 Dec 2026: model wrote [UG Manual] / [Students' Handbook]
-- instead of [S1]/[S2]; the strict parser dropped them, so correct answers
-- stored unverified with no source cards. Code also maps title-brackets
-- back to ids (agent/retrieval.py normalize_title_citation_markers) as a
-- backstop. Idempotent: applies only while the previous wording is present.
update agent_versions
set system_prompt = replace(
  system_prompt,
  $old$begin each factual sentence with its marker, such as [S1], before the factual claim. Never write document titles, page numbers, or URLs.$old$,
  $new$begin each factual sentence with its exact marker copied from the SOURCES block (S followed by a number, like [S1]), before the factual claim. Never write document titles, page numbers, or URLs, and never put a document name inside square brackets.$new$
)
where id = '00000000-0000-0000-0000-000000000101'
  and system_prompt like '%begin each factual sentence with its marker%'
  and system_prompt not like '%never put a document name%';
