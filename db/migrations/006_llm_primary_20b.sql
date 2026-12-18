-- Swap LLM roles: gpt-oss-20b primary, gpt-oss-120b fallback.
-- Measured Dec 2026 on 8 golden factual questions with real retrieval and
-- the agent-identical grounded prompt: equal fact accuracy where answered,
-- 20B TTFT median 669ms vs 120B 743ms; 120B free-tier TPM (8000) exhausted
-- twice during bench bursts. Idempotent jsonb merge.
update agent_versions
set model_config = model_config || '{"llm_primary":"openai/gpt-oss-20b","llm_fallback":"openai/gpt-oss-120b"}'::jsonb
where id = '00000000-0000-0000-0000-000000000101';
