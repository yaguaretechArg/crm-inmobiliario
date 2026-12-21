-- Minimal stand-in for what a Supabase project already has, so the migrations and the RLS
-- tests run on a plain Postgres (local or CI). Never apply this to a Supabase project.

do $$
begin
  if not exists (select 1 from pg_roles where rolname = 'anon') then create role anon nologin noinherit; end if;
  if not exists (select 1 from pg_roles where rolname = 'authenticated') then create role authenticated nologin noinherit; end if;
  if not exists (select 1 from pg_roles where rolname = 'service_role') then create role service_role nologin noinherit bypassrls; end if;
  if not exists (select 1 from pg_roles where rolname = 'supabase_auth_admin') then create role supabase_auth_admin nologin noinherit; end if;
end
$$;

create schema auth;
create table auth.users (
  id uuid primary key default gen_random_uuid(),
  email text unique,
  -- Null until the user opens their invitation or confirms the email (the alta reads it).
  email_confirmed_at timestamptz
);
-- How each user signs in (email, here); the daily backup saves it with auth.users.
create table auth.identities (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references auth.users (id) on delete cascade,
  provider text not null,
  identity_data jsonb not null default '{}',
  -- Generated, as in Supabase: a data-only dump must leave it out.
  email text generated always as (lower(identity_data ->> 'email')) stored
);

-- Same behavior as Supabase: claims come from the request.jwt.claims setting.
create function auth.jwt() returns jsonb language sql stable as $$
  select coalesce(nullif(current_setting('request.jwt.claims', true), ''), '{}')::jsonb
$$;
create function auth.uid() returns uuid language sql stable as $$
  select nullif(auth.jwt() ->> 'sub', '')::uuid
$$;
grant usage on schema auth to anon, authenticated, service_role, supabase_auth_admin;
grant execute on all functions in schema auth to anon, authenticated, service_role, supabase_auth_admin;

create schema storage;
-- The columns Supabase has for the per-bucket limits (Storage enforces them on upload).
create table storage.buckets (id text primary key, name text not null, public boolean default false,
  file_size_limit bigint, allowed_mime_types text[]);
create table storage.objects (
  id uuid primary key default gen_random_uuid(),
  bucket_id text references storage.buckets (id),
  name text not null,
  unique (bucket_id, name)  -- as in Supabase (bucketid_objname): uploads with upsert rely on it
);
create function storage.foldername(name text) returns text[] language sql immutable as $$
  select (string_to_array(name, '/'))[1:array_length(string_to_array(name, '/'), 1) - 1]
$$;
alter table storage.objects enable row level security;
grant usage on schema storage to anon, authenticated, service_role;

-- Supabase keeps extensions in this schema, usable by the API roles (checked on a real project:
-- has_schema_privilege('authenticated', 'extensions', 'usage') is true).
create schema extensions;
grant usage on schema extensions to anon, authenticated, service_role;
grant select, insert, update, delete on storage.objects to authenticated;
grant execute on all functions in schema storage to anon, authenticated, service_role;

-- As in every Supabase project: new tables in public are fully granted to the API roles, so RLS
-- is what limits them (a missing grant never protects anything there). A column-level grant only
-- restricts after revoking the table-level one.
alter default privileges in schema public grant all on tables to anon, authenticated, service_role;
