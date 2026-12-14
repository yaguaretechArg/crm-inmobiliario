-- Who changed the status of a unit (disponible / reservado / vendido) and when.
-- A trigger on units.status writes every change, whatever the writer: the Aguavista function
-- (aguavista_set_lot_status), an admin through the Data API, an import with the service role.
-- Part of the catalog, not of the Aguavista module: every unit has a status.

create table public.unit_status_changes (
  id uuid primary key default gen_random_uuid(),
  org_id uuid not null references public.organizations (id) on delete cascade,
  unit_id uuid not null,
  from_status text not null,
  to_status text not null,
  -- null for the service role (imports, migrations) or once the user is deleted.
  changed_by uuid references public.profiles (id) on delete set null,
  -- clock_timestamp(), not now(): two changes in one transaction (a script, an import) must not tie,
  -- or the "last change" would be picked at random.
  changed_at timestamptz not null default clock_timestamp(),
  foreign key (unit_id, org_id) references public.units (id, org_id) on delete cascade
);
create index unit_status_changes_unit_idx on public.unit_status_changes (unit_id, changed_at desc);

alter table public.unit_status_changes enable row level security;
create policy "members read unit status changes" on public.unit_status_changes
  for select to authenticated using (org_id = (select app.org_id()));
-- Read only: nobody writes the history by hand, only the trigger below.
grant select on public.unit_status_changes to authenticated;

create function app.units_log_status_change() returns trigger
language plpgsql security definer set search_path = ''
as $$
begin
  insert into public.unit_status_changes (org_id, unit_id, from_status, to_status, changed_by)
  values (new.org_id, new.id, old.status, new.status, auth.uid());
  return null;
end
$$;

create trigger units_status_changed after update of status on public.units
  for each row when (old.status is distinct from new.status)
  execute function app.units_log_status_change();
