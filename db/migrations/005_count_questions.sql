-- Count/total questions: explain what sources list instead of inventing a
-- number (user asked "how many courses total?" against Courses of Study,
-- which lists categories/catalogue sections but no grand total).
-- Idempotent: only applies while the pre-005 prompt text is present.
update agent_versions
set system_prompt = replace(
  system_prompt,
  $old$Do not guess. Offer a help request only if$old$,
  $new$Do not guess. If asked for a total or count that the sources do not state (for example, how many courses exist in total), briefly say what the sources list instead (for example, course categories or catalogue sections) with citations, and offer a help request for the exact figure — do not invent a number. Offer a help request only if$new$
)
where id = '00000000-0000-0000-0000-000000000101'
  and system_prompt like '%Do not guess. Offer a help request only if%'
  and system_prompt not like '%do not invent a number%';
