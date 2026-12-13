-- Why a lead was lost: an optional text, only while the lead is in a stage of kind `lost`.
-- - leads_before_write clears it whenever the resulting stage is not `lost` (also through the
--   Data API): leaving Perdido drops it, so a reopened lead never shows an old reason;
-- - the stage-change interaction keeps the reason given when the lead moved to `lost`, so the
--   history keeps every loss even after the lead is reopened and lost again.
-- The API validates it first (length, NUL, only for `lost`: 422); the check is the last net.

alter table public.leads
  add column lost_reason text check (char_length(lost_reason) <= 500);

-- The reason a lead keeps: trimmed, blank is null, and null unless the stage is of kind `lost`.
create function app.lead_lost_reason(p_stage_id uuid, p_reason text) returns text
language sql stable set search_path = ''
as $$
  select case when s.kind = 'lost' then nullif(btrim(p_reason), '') end
  from public.stages s where s.id = p_stage_id
$$;

revoke execute on function app.lead_lost_reason(uuid, text) from public, anon;
grant execute on function app.lead_lost_reason(uuid, text) to authenticated, service_role;

create or replace function app.leads_before_write() returns trigger
language plpgsql set search_path = ''
as $$
declare
  caller_role text := app.org_role();  -- null for the service role and migrations
  user_request boolean := app.is_user_request();
begin
  if tg_op = 'INSERT' then
    if new.stage_id is null then
      select s.id into new.stage_id from public.stages s
      where s.org_id = new.org_id order by s.position limit 1;
    end if;
    if caller_role = 'agent' then
      new.assigned_agent_id := auth.uid();
    end if;
    if user_request then
      new.created_by := auth.uid();
      new.created_at := now();
      new.updated_at := now();
      new.last_interaction_at := null;  -- only interactions move it
    end if;
    perform app.check_assignable(new.org_id, new.assigned_agent_id);
    new.lost_reason := app.lead_lost_reason(new.stage_id, new.lost_reason);
    return new;
  end if;

  if new.org_id <> old.org_id or new.client_id <> old.client_id then
    raise exception 'org_id and client_id cannot change' using errcode = '42501';
  end if;
  if caller_role = 'agent' and new.assigned_agent_id is distinct from old.assigned_agent_id then
    raise exception 'Solo un admin puede reasignar leads' using errcode = '42501';
  end if;
  if new.assigned_agent_id is distinct from old.assigned_agent_id then
    perform app.check_assignable(new.org_id, new.assigned_agent_id);
  end if;
  if user_request then
    new.created_by := old.created_by;
    new.created_at := old.created_at;
    new.created_via := old.created_via;
    new.last_interaction_at := old.last_interaction_at;
  end if;
  new.lost_reason := app.lead_lost_reason(new.stage_id, new.lost_reason);
  new.updated_at := now();
  return new;
end
$$;

create or replace function app.leads_log_stage_change() returns trigger
language plpgsql security definer set search_path = ''
as $$
begin
  insert into public.interactions (org_id, lead_id, type_id, body, details, author_id, occurred_at)
  select new.org_id, new.id, t.id, null,
         jsonb_build_object('from_stage_id', old.stage_id, 'to_stage_id', new.stage_id)
           || jsonb_strip_nulls(jsonb_build_object('lost_reason', new.lost_reason)),
         auth.uid(), now()
  from public.interaction_types t
  where t.org_id = new.org_id and t.key = 'cambio_etapa';
  return null;
end
$$;

create or replace function app.interactions_before_insert() returns trigger
language plpgsql set search_path = ''
as $$
declare
  t_fields text;
  d jsonb := coalesce(new.details, '{}'::jsonb);
  cur text := d ->> 'currency';
begin
  select fields into t_fields from public.interaction_types where id = new.type_id;
  if t_fields is null then  -- unknown, or of another organization (hidden by RLS)
    raise exception 'Tipo de interacción inválido' using errcode = '23514';
  end if;
  new.body := nullif(btrim(new.body), '');
  new.occurred_at := coalesce(new.occurred_at, now());  -- explicit null = now, as in the contract
  if app.is_user_request() then
    new.created_at := now();
  end if;

  if new.occurred_at > now() + interval '1 minute' then
    raise exception 'La fecha no puede ser futura' using errcode = '23514';
  end if;

  if t_fields = 'none' then
    if new.body is null then
      raise exception 'Escribí qué pasó' using errcode = '23514';
    end if;
    new.details := '{}'::jsonb;
  elsif t_fields = 'stage_change' then
    new.details := jsonb_build_object('from_stage_id', d -> 'from_stage_id', 'to_stage_id', d -> 'to_stage_id')
      || jsonb_strip_nulls(jsonb_build_object('lost_reason', d -> 'lost_reason'));
  elsif t_fields = 'assignment' then
    new.details := jsonb_build_object('from_agent', d -> 'from_agent', 'to_agent', d -> 'to_agent');
  else
    if cur is null or cur not in ('USD', 'PYG', 'ARS') then
      raise exception 'Elegí la moneda' using errcode = '23514';
    end if;
    if t_fields = 'amount' then
      if coalesce(jsonb_typeof(d -> 'amount'), '') <> 'number' or (d ->> 'amount')::numeric < 1 then
        raise exception 'Cargá un monto mayor a cero' using errcode = '23514';
      end if;
      new.details := jsonb_build_object('amount', d -> 'amount', 'currency', cur);
    elsif t_fields = 'financing' then
      if coalesce(jsonb_typeof(d -> 'down_payment'), '') <> 'number' or (d ->> 'down_payment')::numeric < 0
         or coalesce(jsonb_typeof(d -> 'installments'), '') <> 'number' or (d ->> 'installments')::numeric < 1
         or coalesce(jsonb_typeof(d -> 'installment'), '') <> 'number' or (d ->> 'installment')::numeric < 1 then
        raise exception 'Completá anticipo, cantidad de cuotas y valor de la cuota' using errcode = '23514';
      end if;
      new.details := jsonb_build_object(
        'plan_name', nullif(btrim(d ->> 'plan_name'), ''),
        'down_payment', d -> 'down_payment',
        'installments', round((d ->> 'installments')::numeric)::int,
        'installment', d -> 'installment',
        'currency', cur
      );
    end if;
  end if;
  return new;
end
$$;
