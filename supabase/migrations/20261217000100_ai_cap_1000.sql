-- The lead assistant's default monthly cap goes from 300 to 1000 loads per organization (decided on
-- 2026-12-14). An organization can still set its own in organizations.settings -> 'ai' -> 'monthly_cap'.
-- Same function as 20261216000100_ai_assistant.sql with only the default changed; `create or replace`
-- keeps its grants.

create or replace function app.reserve_ai_call(p_model text) returns uuid
language plpgsql security definer set search_path = ''
as $$
declare
  v_org uuid := app.org_id();
  v_cap integer;
  v_used integer;
  v_id uuid;
begin
  if v_org is null or not app.has_module('ai_assistant') then
    raise exception 'not found' using errcode = 'P0002';
  end if;
  perform pg_advisory_xact_lock(hashtextextended('ai_usage:' || v_org::text, 0));
  select coalesce(nullif(o.settings -> 'ai' ->> 'monthly_cap', '')::integer, 1000) into v_cap
  from public.organizations o where o.id = v_org;
  select count(*) into v_used
  from public.ai_usage u
  where u.org_id = v_org
    and u.created_at >= date_trunc('month', now() at time zone 'utc') at time zone 'utc'
    and (u.status = 'ok' or (u.status = 'pending' and u.created_at > clock_timestamp() - interval '1 minute'));
  if v_used >= v_cap then
    return null;
  end if;
  insert into public.ai_usage (org_id, user_id, model) values (v_org, auth.uid(), p_model)
  returning id into v_id;
  return v_id;
end
$$;
