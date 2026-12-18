-- Switch embeddings from Gemini to Cloudflare Workers AI (@cf/baai/bge-base-en-v1.5,
-- 768-dim, free daily neuron allocation). Gemini free-tier quota (HTTP 429) was
-- burned by repeated eval runs on 18 Dec 2026.
--
-- ROLLOUT ORDER MATTERS: re-ingest the corpus with Cloudflare embeddings
-- (ingest/ingest.py) before/as this lands. Query vectors from bge against old
-- Gemini document vectors are meaningless; until re-ingest completes, vector
-- scores are garbage and retrieval effectively runs on FTS + the dual gate.
-- Cosine floor also re-measured for bge (18 Dec 2026, golden 52q): answerable
-- cosines mostly >=0.64, unanswerable/injection <=0.63, vs Gemini-era 0.35.
-- Idempotent: only applies while the pre-010 Gemini model ID is present.
update agent_versions
set retrieval_config = retrieval_config || '{"embedding_model":"@cf/baai/bge-base-en-v1.5","min_cosine_similarity":0.62}'::jsonb
where id = '00000000-0000-0000-0000-000000000101'
  and retrieval_config ->> 'embedding_model' = 'gemini-embedding-2';

-- Already-migrated DBs (model already @cf/...): still raise the Gemini-era floor.
update agent_versions
set retrieval_config = retrieval_config || '{"min_cosine_similarity":0.62}'::jsonb
where id = '00000000-0000-0000-0000-000000000101'
  and retrieval_config ->> 'embedding_model' = '@cf/baai/bge-base-en-v1.5'
  and coalesce((retrieval_config ->> 'min_cosine_similarity')::float, 0) < 0.62;
