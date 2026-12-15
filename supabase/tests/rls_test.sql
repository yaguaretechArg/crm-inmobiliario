-- Tenant isolation and permission tests. Same cases as web/src/mocks/api.test.ts, at the
-- database layer: another organization is invisible, a module that is off is invisible,
-- an agent edits only their own leads. Run with supabase/tests/run.sh.
\set ON_ERROR_STOP on
\set QUIET on
\o /dev/null

-- ───────── tiny test helpers ─────────

create schema t;
grant usage on schema t to anon, authenticated;

create function t.ok(cond boolean, what text) returns void language plpgsql as $$
begin
  if cond is distinct from true then raise exception 'FAIL: %', what; end if;
  raise notice 'ok - %', what;
end $$;

-- Runs `stmt` and expects it to fail with `errcode`.
create function t.throws(stmt text, errcode text, what text) returns void language plpgsql as $$
begin
  execute stmt;
  raise exception 'FAIL: % (no error)', what;
exception
  when others then
    if sqlstate like 'P0001' and sqlerrm like 'FAIL:%' then raise; end if;
    if sqlstate <> errcode then raise exception 'FAIL: % (got % %)', what, sqlstate, sqlerrm; end if;
    raise notice 'ok - %', what;
end $$;

-- Number of rows a statement affects (for updates that RLS silently filters).
create function t.affected(stmt text) returns int language plpgsql as $$
declare n int;
begin
  execute stmt;
  get diagnostics n = row_count;
  return n;
end $$;
grant execute on all functions in schema t to anon, authenticated;

-- Impersonates a user the way Supabase does for a request: role + JWT claims.
create function t.login(p_user uuid) returns void language plpgsql as $$
declare
  ev jsonb := public.custom_access_token_hook(jsonb_build_object('user_id', p_user, 'claims', jsonb_build_object('sub', p_user, 'role', 'authenticated')));
begin
  perform set_config('request.jwt.claims', (ev -> 'claims')::text, false);
end $$;

-- ───────── fixtures (as the service role / migrations) ─────────

insert into auth.users (id, email) values
  ('00000000-0000-0000-0000-0000000000a1', 'admin@a.test'),
  ('00000000-0000-0000-0000-0000000000a2', 'agent1@a.test'),
  ('00000000-0000-0000-0000-0000000000a3', 'agent2@a.test'),
  ('00000000-0000-0000-0000-0000000000b1', 'admin@b.test'),
  ('00000000-0000-0000-0000-0000000000c1', 'nobody@c.test');

select set_config('t.org_a', app.create_organization('alfa', 'Inmobiliaria Alfa', '{"display_name":"Alfa","primary":"#FFD500","primary_ink":"#000000"}', '595')::text, false);
select set_config('t.org_b', app.create_organization('beta', 'Inmobiliaria Beta', '{"display_name":"Beta","primary":"#2F6F5E","primary_ink":"#FFFFFF"}')::text, false);

select app.add_member(current_setting('t.org_a')::uuid, '00000000-0000-0000-0000-0000000000a1', 'admin', 'Admin A', 'admin@a.test');
select app.add_member(current_setting('t.org_a')::uuid, '00000000-0000-0000-0000-0000000000a2', 'agent', 'Agente Uno', 'agent1@a.test');
select app.add_member(current_setting('t.org_a')::uuid, '00000000-0000-0000-0000-0000000000a3', 'agent', 'Agente Dos', 'agent2@a.test');
select app.add_member(current_setting('t.org_b')::uuid, '00000000-0000-0000-0000-0000000000b1', 'admin', 'Admin B', 'admin@b.test');

update organization_modules set enabled = true, config = '{"image_width": 3000}'
where org_id = current_setting('t.org_a')::uuid and module_key = 'aguavista';

insert into developments (id, org_id, name, city) values
  ('10000000-0000-0000-0000-00000000000a', current_setting('t.org_a')::uuid, 'Barrio Río', 'Encarnación'),
  ('10000000-0000-0000-0000-00000000000b', current_setting('t.org_b')::uuid, 'Loteo Sur', 'Posadas');
insert into units (id, org_id, development_id, code, title, kind, operation, city, price) values
  ('20000000-0000-0000-0000-00000000000a', current_setting('t.org_a')::uuid, '10000000-0000-0000-0000-00000000000a', 'A-1', 'Lote 1', 'lote', 'venta', 'Encarnación', 1000),
  ('20000000-0000-0000-0000-00000000000b', current_setting('t.org_b')::uuid, '10000000-0000-0000-0000-00000000000b', 'B-1', 'Lote 1', 'lote', 'venta', 'Posadas', 900);
insert into aguavista_lots (unit_id, org_id, number, block, sector) values
  ('20000000-0000-0000-0000-00000000000a', current_setting('t.org_a')::uuid, '1', '10', 'marina'),
  -- A stray module row in an organization without the module: must stay invisible.
  ('20000000-0000-0000-0000-00000000000b', current_setting('t.org_b')::uuid, '1', '1', 'x');

insert into clients (id, org_id, name, phone) values
  ('30000000-0000-0000-0000-00000000000a', current_setting('t.org_a')::uuid, 'Cliente A', '+595 981 000 111'),
  ('30000000-0000-0000-0000-00000000000b', current_setting('t.org_b')::uuid, 'Cliente B', '+54 376 400 0001');
insert into leads (id, org_id, client_id, channel, operation, assigned_agent_id) values
  ('40000000-0000-0000-0000-0000000000a2', current_setting('t.org_a')::uuid, '30000000-0000-0000-0000-00000000000a', 'whatsapp', 'compra', '00000000-0000-0000-0000-0000000000a2'),
  ('40000000-0000-0000-0000-0000000000a3', current_setting('t.org_a')::uuid, '30000000-0000-0000-0000-00000000000a', 'web', 'compra', '00000000-0000-0000-0000-0000000000a3'),
  ('40000000-0000-0000-0000-00000000000b', current_setting('t.org_b')::uuid, '30000000-0000-0000-0000-00000000000b', 'web', 'compra', null);

select set_config('t.type_b', (select id::text from interaction_types where key = 'nota' and org_id = current_setting('t.org_b')::uuid), false);

-- ───────── onboarding and JWT hook ─────────

select t.ok((select count(*) from stages where org_id = current_setting('t.org_a')::uuid) = 7, 'onboarding creates the 7 default stages');
select t.ok((select array_agg(key order by key) from interaction_types where org_id = current_setting('t.org_a')::uuid and system) = '{cambio_etapa,reasignacion}',
  'onboarding creates the system types: stage change and reassignment');
select t.ok((select count(*) from organization_modules where org_id = current_setting('t.org_b')::uuid and enabled) = 0, 'modules start off');
select t.ok((select stage_id from leads where id = '40000000-0000-0000-0000-00000000000b') =
            (select id from stages where org_id = current_setting('t.org_b')::uuid and position = 0), 'a lead without stage starts in the first one');

select t.ok(
  (public.custom_access_token_hook('{"user_id":"00000000-0000-0000-0000-0000000000a2","claims":{"role":"authenticated"}}') -> 'claims')
    @> jsonb_build_object('org_id', current_setting('t.org_a'), 'org_role', 'agent', 'role', 'authenticated'),
  'JWT hook adds org_id and org_role and keeps role');
select t.ok(
  not ((public.custom_access_token_hook('{"user_id":"00000000-0000-0000-0000-0000000000c1","claims":{"org_id":"x"}}') -> 'claims') ? 'org_id'),
  'JWT hook drops org_id for a user without membership');
select t.throws($$ insert into memberships (org_id, user_id, role) select '$$ || current_setting('t.org_b') || $$', '00000000-0000-0000-0000-0000000000a2', 'agent' $$,
  '23505', 'a user has one active membership at a time');

-- ───────── phone normalization ─────────

select t.ok((select array_agg(app.normalize_phone(p, '595')) from unnest(array[
    '0982 000 222', '982 000 222', '595982000222', '+595 982 000 222', '00595 982 000 222', '(0982) 000-222',
    '+595 0982 000 222', '+595 (0)982 000 222', '595 0982 000 222', '00595 0982 000 222']) as p)
  = array_fill('595982000222'::text, array[10]), 'Paraguay: the local and the international forms are one number, also with the 0 after the code');
select t.ok(app.normalize_phone('021 600 100', '595') = '59521600100', 'Paraguay: a landline drops the trunk 0 and gets the code');
select t.ok(app.normalize_phone('+54 9 376 400 0001', '595') = '5493764000001', 'a foreign number with + is kept as written');
select t.ok(app.normalize_phone('0376 15 400 0001', '54') = '0376154000001' and app.normalize_phone('0982 000 222', null) = '0982000222'
            and app.normalize_phone('+595 0982 000 222', '54') = '5950982000222',
  'other countries and agencies without a country keep the digits');
select t.ok(app.fold('Lucía BENÍTEZ') = 'lucia benitez' and app.fold('Ñandutí Güemes') = 'nanduti guemes',
  'free-text search folds case, accents, ñ and ü');
select t.ok(app.fold_pattern('Lucía 10%_a\b') = '%lucia 10\%\_a\\b%'
            and app.fold_pattern(U&'\FF05\FF3F\FF3C') = '%\%\_\\%',
  'the search pattern escapes the wildcards after folding, also the full-width ones unaccent turns into them');
select t.ok((select phone_country from organizations where id = current_setting('t.org_a')::uuid) = '595'
            and (select phone_country from organizations where id = current_setting('t.org_b')::uuid) is null,
  'onboarding stores the country; the old 3-argument call still works');
select t.throws($$ update organizations set phone_country = '+595' where slug = 'beta' $$, '23514', 'the country is digits only');

select t.ok(not exists (select 1 from pg_policies where schemaname = 'public' and cmd = 'ALL'),
  'no FOR ALL policy in public: write policies are split by command (no overlap with the read ones)');
select t.ok((select public from storage.buckets where id = 'org-public') and not (select public from storage.buckets where id = 'org-files'),
  'catalog photos bucket is public; the files bucket stays private');

-- ───────── anonymous ─────────

set role anon;
select set_config('request.jwt.claims', '', false);
select t.ok((select branding ->> 'display_name' from public.organization_branding('ALFA')) = 'Alfa', 'login screen reads the brand by slug without session');
select t.ok((select count(*) from clients) = 0, 'anon sees no clients (RLS: Supabase grants the table, the policies do not)');
select t.throws($$ select app.fold('x') $$, '42501', 'anon cannot call the search folding');
select t.throws($$ select app.fold_pattern('x') $$, '42501', 'anon cannot build a search pattern');
reset role;

-- ───────── agent of A ─────────

select t.login('00000000-0000-0000-0000-0000000000a2');
set role authenticated;

select t.ok((select count(*) from organizations) = 1, 'agent sees only their organization');
select t.ok((select count(*) from clients) = 1 and (select count(*) from leads) = 2, 'agent sees every client and lead of A and nothing of B');
select t.ok(not exists (select 1 from leads where id = '40000000-0000-0000-0000-00000000000b'), 'a lead of B is not found (API: 404)');
select t.ok((select count(*) from memberships) = 3 and (select count(*) from profiles) = 3, 'agent lists the members of A only');
select t.ok((select count(*) from aguavista_lots) = 1, 'module rows are visible when the module is on');
select t.ok(t.affected($$ update aguavista_lots set sector = sector $$) = 0, 'agent cannot edit module rows directly');

select t.throws($$ insert into clients (org_id, name, phone) values ('$$ || current_setting('t.org_b') || $$', 'X', '123456789') $$,
  '42501', 'cannot create a client in another organization');
select t.throws($$ insert into clients (name, phone) values ('Duplicado', '(595) 981-000-111') $$,
  '23505', 'duplicate phone within the organization (API: 409)');
select t.throws($$ insert into clients (name, phone) values ('Duplicado local', '0981 000 111') $$,
  '23505', 'the local form of an existing number is a duplicate too');
insert into clients (id, name, phone, phone_normalized) values ('30000000-0000-0000-0000-0000000000a8', 'Forzado', '0985 123 456', '1');
select t.ok((select phone_normalized from clients where id = '30000000-0000-0000-0000-0000000000a8') = '595985123456',
  'phone_normalized is set by the database, whatever the user sends');
select t.ok(t.affected($$ insert into clients (name, phone) values ('Mismo tel que B', '+54 376 400 0001') $$) = 1,
  'the same phone is fine in another organization');
select t.throws($$ insert into leads (client_id, channel, operation) values ('30000000-0000-0000-0000-00000000000b', 'web', 'compra') $$,
  '23503', 'a lead cannot point to a client of B');
select t.throws($$ insert into leads (client_id, unit_id, channel, operation) values ('30000000-0000-0000-0000-00000000000a', '20000000-0000-0000-0000-00000000000b', 'web', 'compra') $$,
  '23503', 'a lead cannot point to a unit of B');

insert into leads (id, client_id, channel, operation, assigned_agent_id)
values ('40000000-0000-0000-0000-0000000000a9', '30000000-0000-0000-0000-00000000000a', 'instagram', 'alquiler', '00000000-0000-0000-0000-0000000000a3');
select t.ok((select assigned_agent_id from leads where id = '40000000-0000-0000-0000-0000000000a9') = '00000000-0000-0000-0000-0000000000a2',
  'an agent who creates a lead is assigned to it');

-- System columns: the Data API exposes the tables, so the database sets them, not the caller.
insert into leads (id, client_id, channel, operation, created_via, created_by, created_at, updated_at, last_interaction_at)
values ('40000000-0000-0000-0000-0000000000a8', '30000000-0000-0000-0000-00000000000a', 'web', 'compra', 'ia',
        '00000000-0000-0000-0000-0000000000a1', '2020-01-01', '2020-01-01', '2030-01-01');
select t.ok((select created_by = auth.uid() and created_at > now() - interval '1 minute' and updated_at > now() - interval '1 minute'
                    and last_interaction_at is null and created_via = 'ia'
             from leads where id = '40000000-0000-0000-0000-0000000000a8'),
  'on insert, created_by/created_at/updated_at/last_interaction_at are set by the database (created_via is kept)');
select set_config('t.before', (select row(created_by, created_at, created_via, last_interaction_at)::text from leads where id = '40000000-0000-0000-0000-0000000000a2'), false);
update leads set created_by = '00000000-0000-0000-0000-0000000000a3', created_at = '2020-01-01', created_via = 'import',
                 last_interaction_at = '2030-01-01', updated_at = '2020-01-01'
where id = '40000000-0000-0000-0000-0000000000a2';
select t.ok((select row(created_by, created_at, created_via, last_interaction_at)::text = current_setting('t.before') and updated_at > now() - interval '1 minute'
             from leads where id = '40000000-0000-0000-0000-0000000000a2'),
  'on update, created_by/created_at/created_via/last_interaction_at/updated_at cannot be overwritten');
insert into clients (id, name, phone, created_at, updated_at) values ('30000000-0000-0000-0000-0000000000a9', 'Fechas', '0981 222 333', '2020-01-01', '2020-01-01');
select t.ok((select created_at > now() - interval '1 minute' and updated_at > now() - interval '1 minute' from clients where id = '30000000-0000-0000-0000-0000000000a9'),
  'client created_at/updated_at are set by the database on insert');
update clients set created_at = '2020-01-01' where id = '30000000-0000-0000-0000-0000000000a9';
select t.ok((select created_at > now() - interval '1 minute' from clients where id = '30000000-0000-0000-0000-0000000000a9'),
  'client created_at cannot be overwritten');

select t.ok(t.affected($$ update leads set channel = 'otro' where id = '40000000-0000-0000-0000-0000000000a3' $$) = 0,
  'agent cannot edit a lead assigned to someone else (API: 403)');
select t.throws($$ update leads set assigned_agent_id = '00000000-0000-0000-0000-0000000000a3' where id = '40000000-0000-0000-0000-0000000000a2' $$,
  '42501', 'agent cannot reassign their lead');

update leads set stage_id = (select id from stages where position = 1) where id = '40000000-0000-0000-0000-0000000000a2';
select t.ok(exists (
  select 1 from interactions i join interaction_types t on t.id = i.type_id
  where i.lead_id = '40000000-0000-0000-0000-0000000000a2' and t.key = 'cambio_etapa'
    and i.author_id = '00000000-0000-0000-0000-0000000000a2' and i.details ? 'to_stage_id'), 'a stage change is logged in the history');

-- Lost reason: only while the lead is in a `lost` stage; the history keeps it after the lead is reopened.
update leads set lost_reason = 'No le alcanza' where id = '40000000-0000-0000-0000-0000000000a2';
select t.ok((select lost_reason from leads where id = '40000000-0000-0000-0000-0000000000a2') is null,
  'a lost reason is dropped while the lead is not in a lost stage (also through the Data API)');
update leads set stage_id = (select id from stages where kind = 'lost'), lost_reason = '  No le dieron el crédito  '
  where id = '40000000-0000-0000-0000-0000000000a2';
select t.ok((select lost_reason from leads where id = '40000000-0000-0000-0000-0000000000a2') = 'No le dieron el crédito',
  'moving to a lost stage keeps the reason, trimmed');
select t.ok((select i.details ->> 'lost_reason' from interactions i join interaction_types t on t.id = i.type_id
             where i.lead_id = '40000000-0000-0000-0000-0000000000a2' and t.key = 'cambio_etapa'
             order by i.created_at desc, i.id desc limit 1) = 'No le dieron el crédito',
  'the stage change to lost carries the reason in the history');
select t.throws($$ update leads set lost_reason = repeat('x', 501) where id = '40000000-0000-0000-0000-0000000000a2' $$,
  '23514', 'a lost reason is at most 500 characters');
update leads set stage_id = (select id from stages where position = 1) where id = '40000000-0000-0000-0000-0000000000a2';
select t.ok((select lost_reason from leads where id = '40000000-0000-0000-0000-0000000000a2') is null
            and (select count(*) from interactions i join interaction_types t on t.id = i.type_id
                 where i.lead_id = '40000000-0000-0000-0000-0000000000a2' and t.key = 'cambio_etapa'
                   and i.details ->> 'lost_reason' = 'No le dieron el crédito') = 1,
  'reopening drops the reason from the lead and the history keeps it');

select t.throws($$ insert into interactions (lead_id, type_id, author_id, details)
  select '40000000-0000-0000-0000-0000000000a2', id, auth.uid(), '{}' from interaction_types where key = 'cambio_etapa' $$,
  '42501', 'system interaction types cannot be posted');
select t.throws($$ insert into interactions (lead_id, type_id, author_id, details)
  select '40000000-0000-0000-0000-0000000000a2', id, auth.uid(), '{}' from interaction_types where key = 'reasignacion' $$,
  '42501', 'a reassignment cannot be posted by hand');
select t.throws($$ insert into interactions (lead_id, type_id, author_id, body)
  select '40000000-0000-0000-0000-0000000000a3', id, auth.uid(), 'hola' from interaction_types where key = 'llamada' $$,
  '42501', 'agent cannot log on a lead assigned to someone else');
select t.throws($$ insert into interactions (lead_id, type_id, author_id, body)
  select '40000000-0000-0000-0000-0000000000a2', id, '00000000-0000-0000-0000-0000000000a3', 'hola' from interaction_types where key = 'llamada' $$,
  '42501', 'the author is the caller');
select t.throws($$ insert into interactions (lead_id, type_id, author_id, body)
  select '40000000-0000-0000-0000-0000000000a2', id, auth.uid(), '   ' from interaction_types where key = 'llamada' $$,
  '23514', 'a free-text interaction needs a body (API: 422)');
select t.throws($$ insert into interactions (lead_id, type_id, author_id, details)
  select '40000000-0000-0000-0000-0000000000a2', id, auth.uid(), '{"amount": 0, "currency": "USD"}' from interaction_types where key = 'presupuesto' $$,
  '23514', 'an amount must be positive');
select t.throws($$ insert into interactions (lead_id, type_id, author_id, details)
  select '40000000-0000-0000-0000-0000000000a2', id, auth.uid(), '{"currency": "USD"}' from interaction_types where key = 'oferta' $$,
  '23514', 'an amount is required');
select t.throws($$ insert into interactions (lead_id, type_id, author_id, body)
  values ('40000000-0000-0000-0000-0000000000a2', '$$ || current_setting('t.type_b') || $$', auth.uid(), 'x') $$,
  '23514', 'a type of another organization is invalid');
insert into interactions (id, lead_id, type_id, author_id, body, occurred_at, created_at)
select '50000000-0000-0000-0000-0000000000a1', '40000000-0000-0000-0000-0000000000a2', id, auth.uid(), 'llamé', null, '2020-01-01'
from interaction_types where key = 'llamada';
select t.ok((select occurred_at > now() - interval '1 minute' and created_at > now() - interval '1 minute'
             from interactions where id = '50000000-0000-0000-0000-0000000000a1'),
  'an explicit null occurred_at means now, and created_at is set by the database');
select t.ok((select l.last_interaction_at = i.occurred_at from leads l join interactions i on i.lead_id = l.id
             where i.id = '50000000-0000-0000-0000-0000000000a1'),
  'a new interaction moves last_interaction_at even though users cannot write it');
select t.throws($$ insert into interactions (lead_id, type_id, author_id, body, occurred_at)
  select '40000000-0000-0000-0000-0000000000a2', id, auth.uid(), 'x', now() + interval '1 day' from interaction_types where key = 'nota' $$,
  '23514', 'occurred_at cannot be in the future');

insert into interactions (lead_id, type_id, author_id, details, occurred_at)
select '40000000-0000-0000-0000-0000000000a2', id, auth.uid(),
       '{"plan_name": "  30 + 36  ", "down_payment": 3000, "installments": 36.2, "installment": 250, "currency": "USD", "extra": true}',
       '2026-11-01T12:00:00Z'
from interaction_types where key = 'financiacion';
select t.ok((select details from interactions where details ? 'installments') =
            '{"plan_name": "30 + 36", "down_payment": 3000, "installments": 36, "installment": 250, "currency": "USD"}'::jsonb,
  'financing details are validated and stored clean');
select t.ok((select last_interaction_at > '2026-11-01T12:00:00Z' from leads where id = '40000000-0000-0000-0000-0000000000a2'),
  'an older interaction does not move last_interaction_at back');

select t.ok(t.affected($$ update units set price = 1 $$) = 0, 'agent cannot edit the catalog');
select public.aguavista_set_lot_status('20000000-0000-0000-0000-00000000000a', 'reservado');
select t.ok((select status from units where id = '20000000-0000-0000-0000-00000000000a') = 'reservado', 'any member changes a lot status through the module');
select t.ok((select row(from_status, to_status, changed_by)::text from unit_status_changes where unit_id = '20000000-0000-0000-0000-00000000000a')
            = '(disponible,reservado,00000000-0000-0000-0000-0000000000a2)',
  'a status change keeps who made it and the status before');
select t.throws($$ insert into unit_status_changes (org_id, unit_id, from_status, to_status)
  values ('$$ || current_setting('t.org_a') || $$', '20000000-0000-0000-0000-00000000000a', 'reservado', 'vendido') $$,
  '42501', 'nobody writes the status history by hand');
select t.ok(t.affected($$ update unit_status_changes set to_status = 'vendido' $$) = 0, 'the status history cannot be edited (RLS: no rows)');
select t.ok(t.affected($$ delete from unit_status_changes $$) = 0, 'the status history cannot be deleted (RLS: no rows)');
select t.throws($$ select public.aguavista_set_lot_status('20000000-0000-0000-0000-00000000000b', 'vendido') $$,
  'P0002', 'a lot of B is not found');

select t.ok((select count(*) from storage.objects) = 0, 'storage starts empty');
select t.throws($$ insert into storage.objects (bucket_id, name) values ('org-files', '$$ || current_setting('t.org_a') || $$/logo.png') $$,
  '42501', 'agents cannot upload files');
select t.throws($$ insert into storage.objects (bucket_id, name) values ('org-public', '$$ || current_setting('t.org_a') || $$/units/x.jpg') $$,
  '42501', 'agents cannot upload catalog photos');

-- Profile photo: each user writes only their own, at <org>/<user>/avatar; members read it.
select t.ok(t.affected($$ insert into storage.objects (bucket_id, name) values ('avatars', '$$ || current_setting('t.org_a') || $$/00000000-0000-0000-0000-0000000000a2/avatar') $$) = 1,
  'a user uploads their own avatar');
select t.throws($$ insert into storage.objects (bucket_id, name) values ('avatars', '$$ || current_setting('t.org_a') || $$/00000000-0000-0000-0000-0000000000a1/avatar') $$,
  '42501', 'a user cannot upload the avatar of someone else');
select t.throws($$ insert into storage.objects (bucket_id, name) values ('avatars', '$$ || current_setting('t.org_a') || $$/00000000-0000-0000-0000-0000000000a2/otra.png') $$,
  '42501', 'the avatar has one fixed name: no other files in the folder');
select t.ok(t.affected($$ update profiles set full_name = '  Agente Uno  ', avatar_path = '$$ || current_setting('t.org_a') || $$/00000000-0000-0000-0000-0000000000a2/avatar' where id = '00000000-0000-0000-0000-0000000000a2' $$) = 1
            and (select full_name from profiles where id = '00000000-0000-0000-0000-0000000000a2') = 'Agente Uno',
  'a user edits their own name (trimmed) and photo');
select t.throws($$ update profiles set avatar_path = '$$ || current_setting('t.org_a') || $$/00000000-0000-0000-0000-0000000000a1/avatar' where id = '00000000-0000-0000-0000-0000000000a2' $$,
  '23514', 'the photo can only be the user''s own path');
select t.ok(t.affected($$ update profiles set full_name = 'Otro' where id = '00000000-0000-0000-0000-0000000000a1' $$) = 0, 'a user cannot edit the profile of someone else');
select t.throws($$ update profiles set email = 'x@y.z' where id = '00000000-0000-0000-0000-0000000000a2' $$, '42501', 'the email is not edited from the profile');
reset role;

-- ───────── admin of A ─────────

select t.login('00000000-0000-0000-0000-0000000000a1');
set role authenticated;
select t.ok((select count(*) from storage.objects where bucket_id = 'avatars') = 1
            and (select avatar_path from profiles where id = '00000000-0000-0000-0000-0000000000a2') is not null,
  'members see the photo of a teammate');
select set_config('t.last_a2', (select last_interaction_at::text from leads where id = '40000000-0000-0000-0000-0000000000a2'), false);
select t.ok(t.affected($$ update leads set assigned_agent_id = '00000000-0000-0000-0000-0000000000a3' where id = '40000000-0000-0000-0000-0000000000a2' $$) = 1,
  'admin reassigns a lead');
select t.ok((select i.details = '{"from_agent": {"id": "00000000-0000-0000-0000-0000000000a2", "name": "Agente Uno"},
                                  "to_agent": {"id": "00000000-0000-0000-0000-0000000000a3", "name": "Agente Dos"}}'::jsonb
                    and i.author_id = '00000000-0000-0000-0000-0000000000a1'
             from interactions i join interaction_types t on t.id = i.type_id
             where i.lead_id = '40000000-0000-0000-0000-0000000000a2' and t.key = 'reasignacion'),
  'a reassignment is logged in the history with both names and the admin as author');
select t.ok((select last_interaction_at::text from leads where id = '40000000-0000-0000-0000-0000000000a2') = current_setting('t.last_a2'),
  'a reassignment does not count as contact (last_interaction_at stays)');
update leads set assigned_agent_id = '00000000-0000-0000-0000-0000000000a3', channel = 'referido' where id = '40000000-0000-0000-0000-0000000000a2';
update leads set assigned_agent_id = null where id = '40000000-0000-0000-0000-0000000000a2';
select t.ok((select array_agg(i.details -> 'to_agent' order by i.created_at, i.id) from interactions i join interaction_types t on t.id = i.type_id
             where i.lead_id = '40000000-0000-0000-0000-0000000000a2' and t.key = 'reasignacion') = array['{"id": "00000000-0000-0000-0000-0000000000a3", "name": "Agente Dos"}'::jsonb, 'null'::jsonb],
  'keeping the same agent logs nothing; leaving it unassigned logs to_agent null');
update leads set assigned_agent_id = '00000000-0000-0000-0000-0000000000a3' where id = '40000000-0000-0000-0000-0000000000a2';
select t.throws($$ update leads set assigned_agent_id = '00000000-0000-0000-0000-0000000000b1' where id = '40000000-0000-0000-0000-0000000000a2' $$,
  '23503', 'cannot assign a member of another organization');
select t.ok(t.affected($$ update leads set channel = 'otro' where id = '40000000-0000-0000-0000-00000000000b' $$) = 0,
  'admin cannot touch leads of B');
select t.ok(t.affected($$ update units set price = 1100 where id = '20000000-0000-0000-0000-00000000000a' $$) = 1, 'admin edits the catalog');
select t.ok((select count(*) from unit_status_changes where unit_id = '20000000-0000-0000-0000-00000000000a') = 1,
  'editing other columns of a unit does not log a status change');
update units set status = 'vendido' where id = '20000000-0000-0000-0000-00000000000a';
select t.ok((select changed_by from unit_status_changes where unit_id = '20000000-0000-0000-0000-00000000000a' order by changed_at desc, id desc limit 1)
            = '00000000-0000-0000-0000-0000000000a1',
  'a status change through the Data API is logged too, with its author');
select t.ok(t.affected($$ update aguavista_lots set sector = sector $$) = 1, 'admin edits module rows when the module is on');
select t.ok(t.affected($$ insert into storage.objects (bucket_id, name) values ('org-files', '$$ || current_setting('t.org_a') || $$/logo.png') $$) = 1,
  'admin uploads to their organization''s folder');
select t.throws($$ insert into storage.objects (bucket_id, name) values ('org-files', '$$ || current_setting('t.org_b') || $$/logo.png') $$,
  '42501', 'admin cannot upload to another organization''s folder');
select t.ok(t.affected($$ insert into storage.objects (bucket_id, name) values ('org-public', '$$ || current_setting('t.org_a') || $$/units/a-1.jpg') $$) = 1,
  'admin uploads catalog photos to their organization''s public folder');
select t.throws($$ insert into storage.objects (bucket_id, name) values ('org-public', '$$ || current_setting('t.org_b') || $$/units/b-1.jpg') $$,
  '42501', 'admin cannot upload catalog photos to another organization''s folder');
select t.ok(t.affected($$ insert into storage.objects (bucket_id, name) values ('org-public', '$$ || current_setting('t.org_a') || $$/units/a-1.jpg')
  on conflict (bucket_id, name) do update set bucket_id = excluded.bucket_id $$) = 1,
  'admin replaces a catalog photo (upsert)');
select t.ok(t.affected($$ insert into developments (name, city, source_ref) values ('Importado', 'Encarnación', 'dev-1') $$) = 1, 'admin creates a development');
select t.throws($$ insert into developments (name, city, source_ref) values ('Otra vez', 'Encarnación', 'dev-1') $$,
  '23505', 'the source reference is unique per organization (the import updates instead)');
select t.throws($$ insert into organization_modules (org_id, module_key, enabled) values ('$$ || current_setting('t.org_a') || $$', 'chatbot', true)
  on conflict (org_id, module_key) do update set enabled = true $$, '42501', 'admins cannot turn modules on by themselves');
reset role;

-- ───────── admin of B: module off ─────────

select t.login('00000000-0000-0000-0000-0000000000b1');
set role authenticated;
select t.ok((select count(*) from aguavista_lots) = 0, 'module rows are invisible when the module is off (API: 404)');
select t.throws($$ insert into aguavista_lots (unit_id, org_id, number, block, sector)
  values ('20000000-0000-0000-0000-00000000000b', '$$ || current_setting('t.org_b') || $$', '2', '1', 'x') $$,
  '42501', 'admin cannot write module rows when the module is off');
select t.ok((select count(*) from clients) = 1 and (select count(*) from leads) = 1, 'B sees only its own data');
select t.ok((select count(*) from unit_status_changes) = 0, 'B does not see the status history of A');
select t.ok((select count(*) from storage.objects) = 0, 'B does not see files of A');
select t.ok((select count(*) from storage.objects where bucket_id = 'avatars') = 0, 'B does not see the avatars of A');
select t.throws($$ select public.aguavista_set_lot_status('20000000-0000-0000-0000-00000000000b', 'vendido') $$,
  'P0002', 'the module function answers not found when the module is off');
reset role;

-- ───────── stale token ─────────

select t.login('00000000-0000-0000-0000-0000000000a3');  -- token issued while active
update memberships set active = false where user_id = '00000000-0000-0000-0000-0000000000a3';
set role authenticated;
select t.ok((select count(*) from leads) = 0, 'a deactivated member sees nothing even with a valid token');
reset role;

-- Someone who left cannot get new leads; the leads they already had keep the assignment.
select t.login('00000000-0000-0000-0000-0000000000a1');
set role authenticated;
select t.throws($$ update leads set assigned_agent_id = '00000000-0000-0000-0000-0000000000a3' where id = '40000000-0000-0000-0000-0000000000a9' $$,
  '23503', 'cannot reassign a lead to a member who left (API: 422)');
select t.throws($$ insert into leads (client_id, channel, operation, assigned_agent_id) values ('30000000-0000-0000-0000-00000000000a', 'web', 'compra', '00000000-0000-0000-0000-0000000000a3') $$,
  '23503', 'cannot create a lead assigned to a member who left');
select t.ok(t.affected($$ update leads set channel = 'otro' where id = '40000000-0000-0000-0000-0000000000a3' $$) = 1,
  'a lead of a member who left can still be edited and keeps the assignment');
select t.ok(t.affected($$ update leads set assigned_agent_id = null where id = '40000000-0000-0000-0000-0000000000a3' $$) = 1,
  'the admin can take the lead away from a member who left');
reset role;

-- A forged claim pointing to another organization gives nothing either.
select set_config('request.jwt.claims', json_build_object('sub', '00000000-0000-0000-0000-0000000000a2', 'org_id', current_setting('t.org_b'))::text, false);
set role authenticated;
select t.ok((select count(*) from leads) = 0, 'an org_id claim without membership gives nothing');
reset role;

-- ───────── deleting an assigned agent's user ─────────

insert into auth.users (id, email) values ('00000000-0000-0000-0000-0000000000a4', 'agent3@a.test');
select app.add_member(current_setting('t.org_a')::uuid, '00000000-0000-0000-0000-0000000000a4', 'agent', 'Agente Tres', 'agent3@a.test');
insert into leads (id, org_id, client_id, channel, operation, assigned_agent_id) values
  ('40000000-0000-0000-0000-0000000000a4', current_setting('t.org_a')::uuid, '30000000-0000-0000-0000-00000000000a', 'web', 'compra', '00000000-0000-0000-0000-0000000000a4');
delete from auth.users where id = '00000000-0000-0000-0000-0000000000a4';
select t.ok((select assigned_agent_id is null from leads where id = '40000000-0000-0000-0000-0000000000a4'), 'deleting an agent''s user leaves their leads unassigned');
select t.ok((select i.details = '{"from_agent": {"id": "00000000-0000-0000-0000-0000000000a4", "name": null}, "to_agent": null}'::jsonb
             from interactions i join interaction_types t on t.id = i.type_id
             where i.lead_id = '40000000-0000-0000-0000-0000000000a4' and t.key = 'reasignacion'),
  'the history keeps the id of the deleted agent (their name is gone)');

-- ───────── setting the country of an agency that already has clients ─────────

insert into clients (id, org_id, name, phone, created_at) values
  ('30000000-0000-0000-0000-0000000000b2', current_setting('t.org_b')::uuid, 'Local viejo', '0982 000 222', now() - interval '2 days'),
  ('30000000-0000-0000-0000-0000000000b3', current_setting('t.org_b')::uuid, 'Internacional', '+595 982 000 222', now() - interval '1 day'),
  ('30000000-0000-0000-0000-0000000000b4', current_setting('t.org_b')::uuid, 'Otro local', '0985 000 333', now());
select t.ok((select array_agg(client_name) from app.set_phone_country(current_setting('t.org_b')::uuid, '595')) = '{Local viejo}',
  'setting the country lists the client that would duplicate another');
select t.ok((select array_agg(phone_normalized order by name) from clients where id in (
               '30000000-0000-0000-0000-0000000000b2', '30000000-0000-0000-0000-0000000000b3', '30000000-0000-0000-0000-0000000000b4'))
            = '{595982000222,0982000222,595985000333}',
  'the others are recomputed; the duplicate keeps its old number');
select t.throws($$ update clients set notes = 'x' where id = '30000000-0000-0000-0000-0000000000b2' $$,
  '23505', 'editing the listed duplicate answers 409 until it is merged');
select t.throws($$ select app.set_phone_country(gen_random_uuid(), '595') $$, 'P0002', 'an unknown organization is not found');

-- An import with the service role (no user): the change is logged without author.
select set_config('request.jwt.claims', '', false);
update units set status = 'disponible' where id = '20000000-0000-0000-0000-00000000000a';
select t.ok((select row(to_status, changed_by)::text from unit_status_changes where unit_id = '20000000-0000-0000-0000-00000000000a'
             order by changed_at desc, id desc limit 1) = '(disponible,)',
  'a change without a user is logged without author');
-- Two changes in one transaction: the last one is the newest (clock_timestamp, no tie).
begin;
update units set status = 'vendido' where id = '20000000-0000-0000-0000-00000000000a';
update units set status = 'reservado' where id = '20000000-0000-0000-0000-00000000000a';
commit;
select t.ok((select to_status from unit_status_changes where unit_id = '20000000-0000-0000-0000-00000000000a'
             order by changed_at desc, id desc limit 1) = 'reservado'
            and (select count(distinct changed_at) = count(*) from unit_status_changes
                 where unit_id = '20000000-0000-0000-0000-00000000000a'),
  'two changes in one transaction keep their order');
-- Deleting the author's user keeps the change, without author.
update units set status = 'disponible' where id = '20000000-0000-0000-0000-00000000000a';
update unit_status_changes set changed_by = '00000000-0000-0000-0000-0000000000a3'
  where id = (select id from unit_status_changes order by changed_at desc, id desc limit 1);
delete from auth.users where id = '00000000-0000-0000-0000-0000000000a3';
select t.ok((select count(*) from unit_status_changes where unit_id = '20000000-0000-0000-0000-00000000000a') = 6
            and not exists (select 1 from unit_status_changes where changed_by = '00000000-0000-0000-0000-0000000000a3'),
  'deleting the author keeps the status change, without author');

-- ───────── lead assistant (module ai_assistant): monthly cap and usage ─────────

select t.login('00000000-0000-0000-0000-0000000000a2');
set role authenticated;
select t.throws($$ select app.reserve_ai_call('claude-haiku-5-5') $$, 'P0002', 'the assistant is not found while its module is off');
reset role;
insert into organization_modules (org_id, module_key, enabled) values (current_setting('t.org_a')::uuid, 'ai_assistant', true);
update organizations set settings = settings || '{"ai": {"monthly_cap": 2}}' where id = current_setting('t.org_a')::uuid;

select t.login('00000000-0000-0000-0000-0000000000a2');
set role authenticated;
select set_config('t.call1', app.reserve_ai_call('claude-haiku-5-5')::text, false);
select app.finish_ai_call(current_setting('t.call1')::uuid, 'failed', 0, 0, 0, 0, 0);
select set_config('t.call2', app.reserve_ai_call('claude-haiku-5-5')::text, false);
select app.finish_ai_call(current_setting('t.call2')::uuid, 'ok', 1200, 300, 900, 0, 0.000315);
select set_config('t.call3', app.reserve_ai_call('claude-haiku-5-5')::text, false);
select t.ok(current_setting('t.call3') <> '' and app.reserve_ai_call('claude-haiku-5-5') is null,
  'the cap counts finished and running calls, not failed ones: with a cap of 2 the third is refused');
select t.ok((select count(*) from ai_usage) = 0, 'an agent does not read the assistant usage');
select t.throws($$ insert into ai_usage (org_id, model) values ('$$ || current_setting('t.org_a') || $$', 'x') $$,
  '42501', 'nobody writes the assistant usage by hand');
select app.finish_ai_call(current_setting('t.call2')::uuid, 'failed', 0, 0, 0, 0, 0);
reset role;
select t.ok((select status from ai_usage where id = current_setting('t.call2')::uuid) = 'ok',
  'a finished call cannot be finished again');

-- A call left running by a Lambda that died stops counting after a minute.
update ai_usage set created_at = clock_timestamp() - interval '2 minutes' where id = current_setting('t.call3')::uuid;
select t.login('00000000-0000-0000-0000-0000000000a2');
set role authenticated;
select t.ok(app.reserve_ai_call('claude-haiku-5-5') is not null, 'a call pending for more than a minute frees its slot');
reset role;

select t.login('00000000-0000-0000-0000-0000000000a1');
set role authenticated;
select t.ok((select count(*) from ai_usage) = 4
            and (select sum(input_tokens) from ai_usage where status = 'ok') = 1200,
  'the admin reads the assistant usage of their organization');
reset role;
select t.login('00000000-0000-0000-0000-0000000000b1');
set role authenticated;
select t.ok((select count(*) from ai_usage) = 0, 'B does not read the assistant usage of A');
select t.throws($$ select app.reserve_ai_call('claude-haiku-5-5') $$, 'P0002', 'B, without the module, cannot reserve a call');
reset role;

-- Without its own cap, an organization gets the default of 1000 loads a month.
insert into organization_modules (org_id, module_key, enabled) values (current_setting('t.org_b')::uuid, 'ai_assistant', true);
insert into ai_usage (org_id, model, status) select current_setting('t.org_b')::uuid, 'claude-haiku-5-5', 'ok' from generate_series(1, 999);
select t.login('00000000-0000-0000-0000-0000000000b1');
set role authenticated;
select t.ok(app.reserve_ai_call('claude-haiku-5-5') is not null and app.reserve_ai_call('claude-haiku-5-5') is null,
  'the default cap is 1000: with 999 used the next one passes and the one after is refused');
reset role;

\echo 'all RLS tests passed'
