-- Free-text search that ignores case and accents: "lucia" finds "Lucía", "benitez" finds "Benítez".
-- The API compares `app.fold(column) like app.fold_pattern(text)` in every free-text search
-- (clients, leads, developments, units); the mock (web/src/mocks/handlers.ts, `includes`) folds
-- the same way.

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

-- `%text%` for LIKE on folded columns, with the user's text taken literally. It escapes AFTER
-- folding: unaccent turns the full-width percent, low line and backslash (U+FF05, U+FF3F, U+FF3C)
-- into "%", "_" and "\", so a pattern escaped before folding would get live wildcards back.
create function app.fold_pattern(p_text text) returns text
language sql immutable strict parallel safe
set search_path = ''
as $$
  select '%' || replace(replace(replace(app.fold(p_text), '\', '\\'), '%', '\%'), '_', '\_') || '%'
$$;

revoke execute on function app.fold(text), app.fold_pattern(text) from public, anon;
grant execute on function app.fold(text), app.fold_pattern(text) to authenticated, service_role;
