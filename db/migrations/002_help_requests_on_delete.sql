-- Allow 30-day call retention cleanup to preserve help_requests (set call_id to null on delete)
do $$
begin
  if exists (
    select 1 from pg_constraint where conname = 'help_requests_call_id_fkey'
  ) then
    alter table help_requests drop constraint help_requests_call_id_fkey;
  end if;
  alter table help_requests
    add constraint help_requests_call_id_fkey
    foreign key (call_id) references calls (id) on delete set null;
end $$;
