-- Marker-first citation instruction for the active voice prompt.
-- Live failure 19 Dec 2026: correct course-credit answers stored with
-- unverified=true and no source card because the model omitted trailing
-- [S#] markers. Beginning each factual sentence with its marker is
-- followed more reliably than appending it (and mirrors recording
-- provenance as data before the claim). Catalogue citations are also
-- attached by code in agent/pipeline.py as a structural backstop.
-- Idempotent: applies only while the old wording is present.
update agent_versions
set system_prompt = replace(
  system_prompt,
  $old$end each factual sentence with its marker, such as [S1].$old$,
  $new$begin each factual sentence with its marker, such as [S1], before the factual claim.$new$
)
where id = '00000000-0000-0000-0000-000000000101'
  and system_prompt like '%end each factual sentence with its marker%'
  and system_prompt not like '%begin each factual sentence with its marker%';
