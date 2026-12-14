-- Module `ai_assistant`: the lead assistant (POST /ai/lead-proposals) reads a pasted or dictated
-- conversation with Claude and proposes the client, the lead and the first interaction. It never
-- saves anything; the screen saves with the usual endpoints once the agent confirms.

alter table public.organization_modules drop constraint organization_modules_module_key_check;
alter table public.organization_modules add constraint organization_modules_module_key_check
  check (module_key in ('aguavista', 'chatbot', 'meta_inbox', 'public_lots', 'ai_assistant'));

-- One row per call to the model: what it cost (tokens and an estimate in USD) and how it ended.
-- `pending` while the call is running; it counts against the monthly cap so that requests arriving
-- meanwhile cannot all pass it. A pending row older than a minute (a Lambda that died) stops counting.
create table public.ai_usage (
  id uuid primary key default gen_random_uuid(),
  org_id uuid not null references public.organizations (id) on delete cascade,
  user_id uuid references public.profiles (id) on delete set null,
  model text not null,
  status text not null default 'pending' check (status in ('pending', 'ok', 'failed')),
  input_tokens integer not null default 0 check (input_tokens >= 0),
  output_tokens integer not null default 0 check (output_tokens >= 0),
  cache_read_tokens integer not null default 0 check (cache_read_tokens >= 0),
  cache_write_tokens integer not null default 0 check (cache_write_tokens >= 0),
  cost_usd numeric(12, 6) not null default 0 check (cost_usd >= 0),
  -- clock_timestamp(): several calls of one organization in the same second must keep their order.
  created_at timestamptz not null default clock_timestamp(),
  finished_at timestamptz
);
create index ai_usage_org_month_idx on public.ai_usage (org_id, created_at);

alter table public.ai_usage enable row level security;
create policy "admins read the assistant usage of their organization" on public.ai_usage
  for select to authenticated using (org_id = (select app.org_id()) and (select app.is_admin()));
-- Written only by the two functions below (Supabase grants every table to the API roles by default).
revoke insert, update, delete, truncate on public.ai_usage from anon, authenticated;

-- Takes a slot of the monthly cap BEFORE the slow call, under a lock per organization, so a burst
-- of requests cannot all pass the cap. Returns the usage row to finish, or null when the cap is
-- reached (the API answers 429 ai_limit_reached). The module being off is "not found" (404).
-- The cap is organizations.settings -> 'ai' -> 'monthly_cap' (default 300), counted per calendar
-- month in UTC.
create function app.reserve_ai_call(p_model text) returns uuid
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
  select coalesce(nullif(o.settings -> 'ai' ->> 'monthly_cap', '')::integer, 300) into v_cap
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

-- Ends a reserved call: `ok` with what it used, or `failed` (a failure frees its slot).
create function app.finish_ai_call(
  p_id uuid, p_status text, p_input integer, p_output integer, p_cache_read integer, p_cache_write integer, p_cost numeric
) returns void
language plpgsql security definer set search_path = ''
as $$
begin
  if p_status not in ('ok', 'failed') then
    raise exception 'invalid status' using errcode = '23514';
  end if;
  update public.ai_usage
  set status = p_status, input_tokens = p_input, output_tokens = p_output,
      cache_read_tokens = p_cache_read, cache_write_tokens = p_cache_write, cost_usd = p_cost,
      finished_at = clock_timestamp()
  where id = p_id and org_id = app.org_id() and user_id = auth.uid() and status = 'pending';
end
$$;

revoke execute on function app.reserve_ai_call(text), app.finish_ai_call(uuid, text, integer, integer, integer, integer, numeric) from public, anon;
grant execute on function app.reserve_ai_call(text), app.finish_ai_call(uuid, text, integer, integer, integer, integer, numeric) to authenticated, service_role;
