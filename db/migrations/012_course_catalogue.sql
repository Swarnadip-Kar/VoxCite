-- Structured course catalogue (Courses of Study description pages).
-- One row per course header parsed at ingest: code/title/credits/L-T-P/page.
-- Credit questions are answered from these code-verified rows (injected as
-- cited sources) instead of relying on chunk ranking alone, which is how
-- "Data Structures" previously returned CSL606 (Advanced Data Structure).
-- Populated by ingest.py for the curriculum document only; re-ingesting
-- that document deletes and re-inserts its rows in the same transaction
-- as its chunks. Lookup code fails soft (returns no rows) until this
-- migration has been applied and the document re-ingested.
create table if not exists courses (
  id uuid primary key,
  document_id uuid not null references documents on delete cascade,
  code text not null,
  title text not null,
  credits numeric not null,
  ltp text not null,
  page int,
  unique (document_id, code, page)
);

create index if not exists courses_code_idx on courses (upper(code));
create index if not exists courses_document_id_idx on courses (document_id);
