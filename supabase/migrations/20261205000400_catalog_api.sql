-- Catalog served by the API, and imported from what was surveyed on each agency's website.
--
-- - Bucket `org-public`, one folder per organization (`<org_id>/...`), readable by anyone with the
--   URL: catalog photos, the same ones the agency publishes on its website. Nothing private goes
--   here (that stays in `org-files`). Admins write only their organization's folder; the import
--   script writes with the service role. Files are read through their public URL; the SELECT policy
--   only lets members list their own folder (replacing a file, an upsert, needs to see it).
-- - developments.source_ref: the id on the website the catalog was surveyed from ("dev-118"), so the
--   import can run again without duplicating (units already have `code`, unique per organization).
-- - The admins' write policies of the catalog and of Aguavista's lots were FOR ALL, which also
--   covers SELECT and overlapped the members' read policy (Supabase advisor:
--   multiple_permissive_policies, on developments, units and aguavista_lots). They are split by command.

insert into storage.buckets (id, name, public)
values ('org-public', 'org-public', true)
on conflict (id) do nothing;

create policy "members list their organization's public files" on storage.objects
  for select to authenticated
  using (bucket_id = 'org-public' and (storage.foldername(name))[1] = (select app.org_id())::text);
create policy "admins upload public files to their organization's folder" on storage.objects
  for insert to authenticated
  with check (bucket_id = 'org-public' and (storage.foldername(name))[1] = (select app.org_id())::text and (select app.is_admin()));
create policy "admins replace their organization's public files" on storage.objects
  for update to authenticated
  using (bucket_id = 'org-public' and (storage.foldername(name))[1] = (select app.org_id())::text and (select app.is_admin()))
  with check (bucket_id = 'org-public' and (storage.foldername(name))[1] = (select app.org_id())::text and (select app.is_admin()));
create policy "admins delete their organization's public files" on storage.objects
  for delete to authenticated
  using (bucket_id = 'org-public' and (storage.foldername(name))[1] = (select app.org_id())::text and (select app.is_admin()));

alter table public.developments add column source_ref text check (source_ref is null or btrim(source_ref) <> '');
alter table public.developments add constraint developments_org_source_ref_key unique (org_id, source_ref);

drop policy "admins write developments" on public.developments;
create policy "admins create developments" on public.developments
  for insert to authenticated
  with check (org_id = (select app.org_id()) and (select app.is_admin()));
create policy "admins edit developments" on public.developments
  for update to authenticated
  using (org_id = (select app.org_id()) and (select app.is_admin()))
  with check (org_id = (select app.org_id()) and (select app.is_admin()));
create policy "admins delete developments" on public.developments
  for delete to authenticated
  using (org_id = (select app.org_id()) and (select app.is_admin()));

drop policy "admins write units" on public.units;
create policy "admins create units" on public.units
  for insert to authenticated
  with check (org_id = (select app.org_id()) and (select app.is_admin()));
create policy "admins edit units" on public.units
  for update to authenticated
  using (org_id = (select app.org_id()) and (select app.is_admin()))
  with check (org_id = (select app.org_id()) and (select app.is_admin()));
create policy "admins delete units" on public.units
  for delete to authenticated
  using (org_id = (select app.org_id()) and (select app.is_admin()));

drop policy "admins write lots when the module is on" on public.aguavista_lots;
create policy "admins create lots when the module is on" on public.aguavista_lots
  for insert to authenticated
  with check (org_id = (select app.org_id()) and (select app.is_admin()) and (select app.has_module('aguavista')));
create policy "admins edit lots when the module is on" on public.aguavista_lots
  for update to authenticated
  using (org_id = (select app.org_id()) and (select app.is_admin()) and (select app.has_module('aguavista')))
  with check (org_id = (select app.org_id()) and (select app.is_admin()) and (select app.has_module('aguavista')));
create policy "admins delete lots when the module is on" on public.aguavista_lots
  for delete to authenticated
  using (org_id = (select app.org_id()) and (select app.is_admin()) and (select app.has_module('aguavista')));
