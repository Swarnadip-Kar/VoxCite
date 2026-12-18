-- Switch TTS to Deepgram Flux Indian-English voice (flux-rohan-en):
-- Aura-2 has no en-IN voice and its US voices mispronounce "Bhilai"
-- (measured via TTS->STT roundtrip: heard as "Byline"). Idempotent
-- jsonb merge; safe to re-run. Female alternative: flux-meena-en.
update agent_versions
set model_config = model_config || '{"tts_model":"flux-rohan-en"}'::jsonb
where id = '00000000-0000-0000-0000-000000000101';
