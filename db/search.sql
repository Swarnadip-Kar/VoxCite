-- Shared hybrid vector + FTS reciprocal rank fusion search function (Design Doc §8)
create or replace function search_chunks(
  query_text text,
  query_embedding vector(768) default null,
  filter_batch text default null,
  top_k int default 3,
  candidate_k int default 20
)
returns table (
  chunk_id uuid,
  document_id uuid,
  title text,
  official_url text,
  doc_type text,
  applies_to text,
  academic_year text,
  page int,
  heading text,
  content text,
  cosine_similarity double precision,
  fts_rank double precision,
  rrf_score double precision
)
language sql
stable
as $$
  with active_docs as (
    select
      d.id,
      d.title,
      d.official_url,
      d.doc_type,
      d.applies_to,
      d.academic_year
    from documents d
    where d.status = 'active'
      and (
        filter_batch is null
        or btrim(filter_batch) = ''
        or d.applies_to is null
        or lower(d.applies_to) in ('all', 'unconfirmed')
        or d.applies_to ilike '%' || btrim(filter_batch) || '%'
      )
  ),
  vec_candidates as (
    select
      c.id as chunk_id,
      (1.0 - (c.embedding <=> query_embedding))::double precision as cosine_similarity,
      row_number() over (order by c.embedding <=> query_embedding asc) as vec_rank
    from chunks c
    join active_docs d on d.id = c.document_id
    where query_embedding is not null
    order by c.embedding <=> query_embedding asc
    limit candidate_k
  ),
  ts_query as (
    select
      nullif(plainto_tsquery('english', coalesce(nullif(btrim(query_text), ''), ''))::text, '') as plain_txt
  ),
  parsed_ts as (
    select
      case
        when plain_txt is null then ''::tsquery
        else to_tsquery('english', replace(plain_txt, ' & ', ' | '))
      end as q_or,
      case
        when plain_txt is null then ''::tsquery
        else plain_txt::tsquery
      end as q_and
    from ts_query
  ),
  fts_candidates as (
    select
      c.id as chunk_id,
      (
        ts_rank(c.tsv, pt.q_or, 1)
        + case when pt.q_and <> ''::tsquery and c.tsv @@ pt.q_and then 0.5 else 0.0 end
      )::double precision as fts_rank,
      row_number() over (
        order by (
          ts_rank(c.tsv, pt.q_or, 1)
          + case when pt.q_and <> ''::tsquery and c.tsv @@ pt.q_and then 0.5 else 0.0 end
        ) desc
      ) as fts_rank_pos
    from chunks c
    join active_docs d on d.id = c.document_id
    cross join parsed_ts pt
    where pt.q_or <> ''::tsquery
      and c.tsv @@ pt.q_or
    order by fts_rank desc
    limit candidate_k
  ),
  fused as (
    select
      coalesce(v.chunk_id, f.chunk_id) as chunk_id,
      coalesce(
        v.cosine_similarity,
        case
          when query_embedding is not null then (
            select (1.0 - (c2.embedding <=> query_embedding))::double precision
            from chunks c2
            where c2.id = coalesce(v.chunk_id, f.chunk_id)
          )
          else null
        end
      ) as cosine_similarity,
      f.fts_rank,
      (
        coalesce(1.0 / (60.0 + v.vec_rank), 0.0) +
        coalesce(1.0 / (60.0 + f.fts_rank_pos), 0.0)
      )::double precision as rrf_score
    from vec_candidates v
    full outer join fts_candidates f on f.chunk_id = v.chunk_id
  )
  select
    c.id as chunk_id,
    d.id as document_id,
    d.title,
    d.official_url,
    d.doc_type,
    d.applies_to,
    d.academic_year,
    c.page,
    c.heading,
    c.content,
    fused.cosine_similarity,
    fused.fts_rank,
    fused.rrf_score
  from fused
  join chunks c on c.id = fused.chunk_id
  join active_docs d on d.id = c.document_id
  order by fused.rrf_score desc, coalesce(fused.cosine_similarity, 0.0) desc
  limit top_k;
$$;
