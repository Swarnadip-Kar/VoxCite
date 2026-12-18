-- Milestone M2/M4 initial schema (Design Doc §10)
create extension if not exists vector;

create table if not exists businesses (
  id uuid primary key,
  name text not null
);

create table if not exists users (
  id uuid primary key,
  business_id uuid not null references businesses,
  email text unique not null,
  role text not null check (role in ('owner', 'viewer'))
);

create table if not exists agents (
  id uuid primary key,
  business_id uuid not null references businesses,
  name text not null,
  active_version_id uuid
);

create table if not exists agent_versions (
  id uuid primary key,
  agent_id uuid not null references agents,
  version int not null,
  system_prompt text not null,
  model_config jsonb not null,
  tool_config jsonb not null,
  retrieval_config jsonb not null,
  created_at timestamptz default now(),
  unique (agent_id, version)
);

do $$
begin
  if not exists (
    select 1 from pg_constraint where conname = 'agents_active_version_id_fkey'
  ) then
    alter table agents
      add constraint agents_active_version_id_fkey
      foreign key (active_version_id) references agent_versions (id);
  end if;
end $$;

create table if not exists web_endpoints (
  slug text primary key,
  agent_id uuid not null references agents
);

create table if not exists documents (
  id uuid primary key,
  business_id uuid not null references businesses,
  title text not null,
  official_url text not null,
  sha256 text not null,
  applies_to text,
  academic_year text,
  doc_type text,
  status text not null check (status in ('active', 'superseded')),
  fetched_at timestamptz not null,
  unique (official_url, sha256)
);

create table if not exists chunks (
  id uuid primary key,
  document_id uuid not null references documents on delete cascade,
  page int,
  heading text,
  content text not null,
  embedding vector(768) not null,
  tsv tsvector generated always as (to_tsvector('english', content)) stored
);

create index if not exists chunks_tsv_idx on chunks using gin (tsv);
create index if not exists chunks_document_id_idx on chunks (document_id);

create table if not exists calls (
  id uuid primary key,
  agent_version_id uuid not null references agent_versions,
  channel text not null check (channel in ('voice', 'text')),
  room_name text,
  client_hash text,
  status text not null,
  started_at timestamptz not null,
  ended_at timestamptz,
  end_reason text
);

create table if not exists call_turns (
  id uuid primary key,
  call_id uuid not null references calls on delete cascade,
  seq int not null,
  speaker text not null check (speaker in ('user', 'agent')),
  transcript text not null,
  citations jsonb,
  latency jsonb,
  interrupted boolean default false,
  event_id uuid unique not null,
  created_at timestamptz not null,
  unique (call_id, seq)
);

create table if not exists help_requests (
  id uuid primary key,
  call_id uuid references calls,
  question text not null,
  contact_email text,
  status text not null default 'open',
  created_at timestamptz default now()
);
