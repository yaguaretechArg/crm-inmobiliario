-- The demo organization (supabase/demo/seed-rioclaro.sql): it loads once, keeps every module off, is
-- and its leads are consistent with their history.
-- run.sh applies the seed before this file. Same style as rls_test.sql.
\set ON_ERROR_STOP on
\set QUIET on

do $test$
declare
  v_org uuid := (select id from public.organizations where slug = 'rioclaro');
begin
  if v_org is null then raise exception 'FAIL: the demo organization was not created'; end if;

  if exists (select 1 from public.organization_modules where org_id = v_org and enabled) then
    raise exception 'FAIL: the demo organization must have every module off (no Aguavista)';
  end if;
  if exists (select 1 from public.aguavista_lots where org_id = v_org) then
    raise exception 'FAIL: the demo organization has Aguavista lots';
  end if;
  if (select count(*) from public.developments where org_id = v_org) < 3
     or (select count(*) from public.units where org_id = v_org) < 10
     or (select count(*) from public.leads where org_id = v_org) < 10
     or (select count(*) from public.interactions where org_id = v_org) < 30 then
    raise exception 'FAIL: the demo organization lacks example data';
  end if;
  raise notice 'ok - the demo organization has its catalog, leads and history, and no module on';

  -- A lead lives in a stage of its own organization, and a lost one says why.
  if exists (select 1 from public.leads l join public.stages s on s.id = l.stage_id where s.org_id <> l.org_id) then
    raise exception 'FAIL: a demo lead points at a stage of another organization';
  end if;
  if exists (select 1 from public.leads l join public.stages s on s.id = l.stage_id
             where s.kind = 'lost' and l.lost_reason is null) then
    raise exception 'FAIL: a lost demo lead has no reason';
  end if;
  -- The last stage-change of each lead is the stage it is in.
  if exists (
    select 1 from public.leads l
    where l.org_id = v_org
      and exists (select 1 from public.interactions i join public.interaction_types t on t.id = i.type_id
                  where i.lead_id = l.id and t.key = 'cambio_etapa')
      and l.stage_id::text is distinct from (
        select i.details ->> 'to_stage_id' from public.interactions i join public.interaction_types t on t.id = i.type_id
        where i.lead_id = l.id and t.key = 'cambio_etapa' order by i.occurred_at desc limit 1)) then
    raise exception 'FAIL: a demo lead is in a stage that its history does not end in';
  end if;
  raise notice 'ok - the demo leads are consistent with their history';
end
$test$;

\ir ../demo/seed-rioclaro.sql

do $test$
begin
  if (select count(*) from public.clients where org_id = (select id from public.organizations where slug = 'rioclaro')) <> 12 then
    raise exception 'FAIL: running the demo seed again duplicated its clients';
  end if;
  raise notice 'ok - the demo seed can run again without duplicating';
end
$test$;

\echo 'demo seed tests passed'
