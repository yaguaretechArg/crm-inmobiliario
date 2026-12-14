-- Profile photo: each user uploads their own to the private bucket `avatars` and the members of
-- their organization see it. The API stores the path (`PATCH /me`) and returns `avatar_path`; the
-- front signs the URLs with the user's session (createSignedUrls), so listing leads or agents makes
-- no extra call to Storage from the API.

-- Its own bucket: the size and type limits are per bucket, and Storage itself enforces them.
insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values ('avatars', 'avatars', false, 2 * 1024 * 1024, array['image/jpeg', 'image/png', 'image/webp'])
on conflict (id) do update
  set public = excluded.public,
      file_size_limit = excluded.file_size_limit,
      allowed_mime_types = excluded.allowed_mime_types;

-- One fixed path per person: <org_id>/<user_id>/avatar. Replacing the photo overwrites it, so no
-- orphan files pile up. Members of the organization read; only the owner writes.
create policy "members read avatars of their organization" on storage.objects
  for select to authenticated
  using (bucket_id = 'avatars' and (storage.foldername(name))[1] = (select app.org_id())::text);
create policy "users upload their own avatar" on storage.objects
  for insert to authenticated
  with check (bucket_id = 'avatars' and name = (select app.org_id())::text || '/' || (select auth.uid())::text || '/avatar');
create policy "users replace their own avatar" on storage.objects
  for update to authenticated
  using (bucket_id = 'avatars' and name = (select app.org_id())::text || '/' || (select auth.uid())::text || '/avatar')
  with check (bucket_id = 'avatars' and name = (select app.org_id())::text || '/' || (select auth.uid())::text || '/avatar');
create policy "users delete their own avatar" on storage.objects
  for delete to authenticated
  using (bucket_id = 'avatars' and name = (select app.org_id())::text || '/' || (select auth.uid())::text || '/avatar');

alter table public.profiles add column avatar_path text;

-- The user edits their own name and photo (the API's PATCH /me; the email does not change here).
-- Only those two columns are writable, and the photo can only be the user's own path in the
-- organization of their session, also through the Data API.
create policy "users update their own profile" on public.profiles
  for update to authenticated
  using (id = (select auth.uid())) with check (id = (select auth.uid()));
-- Supabase grants UPDATE on the whole table by default: revoke it, or the column grant limits nothing.
revoke update on public.profiles from anon, authenticated;
grant update (full_name, avatar_path) on public.profiles to authenticated;

create function app.profiles_before_update() returns trigger
language plpgsql set search_path = ''
as $$
begin
  new.full_name := btrim(new.full_name);
  if new.avatar_path is distinct from old.avatar_path and new.avatar_path is not null
     and app.is_user_request()
     and new.avatar_path <> app.org_id()::text || '/' || new.id::text || '/avatar' then
    raise exception 'Foto inválida' using errcode = '23514';
  end if;
  return new;
end
$$;

create trigger profiles_before_update before update on public.profiles
  for each row execute function app.profiles_before_update();
