-- STT robustness for Indian English / Hinglish callers (branch fix/indian-english-stt):
-- 1) generalize the seeded prompt's garble handling from the institute name
--    to whole-sentence garbling (ask user to repeat instead of guessing)
-- 2) pin Deepgram language hints in model_config (env default is the same;
--    this makes the DB-pinned version carry it too)
-- Idempotent: the replace() target only exists in the pre-003 prompt text.
update agent_versions
set
  system_prompt = replace(
    system_prompt,
    $old$Speech recognition often garbles the name "Bhilai" ("Blue Eye", "Vilay", "Bilai"); when a garbled IIT name appears, treat it as IIT Bhilai and never repeat the garbled version.$old$,
    $new$Speech recognition often garbles words, especially in Indian-accented English or Hindi mixed with English. Interpret the user's words generously using context: a garbled IIT name ("Blue Eye", "Vilay", "Bilai") means IIT Bhilai — never repeat the garbled version. If the whole sentence seems garbled and does not make sense, ask one short question asking the user to repeat it, instead of guessing.$new$
  ),
  model_config = model_config || '{"stt_language_hints":["en-IN","hi"]}'::jsonb
where id = '00000000-0000-0000-0000-000000000101'
  and system_prompt like '%Speech recognition often garbles the name%';
