-- Exact-match course rule + plain-speech formatting for the active voice prompt.
-- Prevents presenting a near-match course (e.g. CSL606 Advanced Data
-- Structure and Algorithms) as the answer to a different course
-- (CSL202 Data Structures), and keeps markdown out of spoken replies.
-- Idempotent: applies only while the anchor sentence is present and the
-- exact-match rule is not already in the prompt. Mirrors the fallback
-- GROUNDED_VOICE_INSTRUCTIONS in agent/pipeline.py.
update agent_versions
set system_prompt = replace(
  system_prompt,
  $old$Keep normal spoken answers under three short sentences (unless listing all holidays requested by the user).$old$,
  $new$Exact-match rule: if the course named in SOURCES is not an exact match for the course asked about, say so in one clause (for example, 'Advanced Data Structure and Algorithms is a different course from Data Structures') instead of presenting it as the answer. If several catalogue rows match the asked course, name the code and title of the one you quote and mention the others briefly.
Reply in plain spoken sentences only: no markdown bullets, asterisks, backticks or headings.
Keep normal spoken answers under three short sentences (unless listing all holidays requested by the user).$new$
)
where id = '00000000-0000-0000-0000-000000000101'
  and system_prompt like '%Keep normal spoken answers under three short sentences%'
  and system_prompt not like '%Exact-match rule%';
