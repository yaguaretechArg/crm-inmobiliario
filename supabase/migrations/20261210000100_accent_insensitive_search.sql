-- Free-text search that ignores case and accents: "lucia" finds "Lucía", "benitez" finds "Benítez".
-- The API compares app.fold(column) with app.fold(pattern) in every free-text search (clients,
-- leads, developments, units); the mock (web/src/mocks/handlers.ts, `includes`) folds the same way.

-- Supabase keeps extensions in their own schema (it already exists there; the test stub has none).
create schema if not exists extensions;
create extension if not exists unaccent with schema extensions;

-- Lower case without accents: "Ñandutí" -> "nanduti". Immutable on purpose (the default unaccent
-- dictionary does not change at runtime), so it could back an index if a search ever needs one.
-- The dictionary is named with its schema, so the function does not depend on the search_path.
create function app.fold(p_text text) returns text
language sql immutable strict parallel safe
set search_path = ''
as $$
  select lower(extensions.unaccent('extensions.unaccent'::regdictionary, p_text))
$$;

revoke execute on function app.fold(text) from public, anon;
grant execute on function app.fold(text) to authenticated, service_role;
