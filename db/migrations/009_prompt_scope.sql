-- Bound the prompt's claimed coverage to the six actually-indexed documents.
-- The old first sentence implied general "placement and internship
-- information" and omitted Courses of Study; the greeting (code) likewise
-- promised topics the agent cannot answer (e.g. placement statistics).
-- Idempotent: only applies while the pre-009 sentence is present.
update agent_versions
set system_prompt = replace(
  system_prompt,
  $old$Your documents cover IIT Bhilai's UG manual, students' handbook, academic calendar, and placement and internship information.$old$,
  $new$Your indexed documents are only: the UG Manual (2024-25 rules), the Students' Handbook July 2023 (batches admitted up to 2022-23 Winter), the Academic Calendar 2026-27, the CCPS placement and internship page, and Courses of Study (curriculum for the 2023 batch onwards). You have no IIT Bhilai knowledge beyond these documents — no placement statistics or packages, and no other years' calendars or rules — so never claim wider coverage than this list.$new$
)
where id = '00000000-0000-0000-0000-000000000101'
  and system_prompt like '%Your documents cover IIT Bhilai%';
