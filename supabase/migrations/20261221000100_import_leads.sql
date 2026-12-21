-- Importing leads from a spreadsheet (POST /imports/leads). The API parses and checks each row's
-- format (lengths, values, dates) and hands the valid rows here; this function resolves what lives in
-- the database (stage, agent, unit, development, existing client), joins the client by phone and
-- writes, one row at a time.
--
-- SECURITY DEFINER: an imported lead keeps the date it was asked on (created_at), which the triggers
-- overwrite with now() for every user request. Running as the owner it bypasses RLS, so every lookup
-- and every write is scoped to the caller's organization by hand, and only an admin can call it.
--
-- Rows (jsonb array, already clean): row, name, phone, email, client_notes, operation, channel,
-- stage, lost_reason, agent_email, unit_code, development, created_on, note, note_on (dates as
-- YYYY-MM-DD, counted in the organization's country: noon of that day, or now if that is later).
--
-- Imports of one organization run one at a time (an advisory lock until the transaction ends): each
-- row reads «does this client, this lead exist?» before writing, and two imports at once (a double
-- click on confirm, two admins) would both read «no» and both write.
--
-- Each row runs in its own subtransaction: an error undoes that row only and is reported with its
-- message. With p_dry_run every row runs (so the second row of a repeated phone sees the client of
-- the first) and everything is undone at the end; the results say what would happen.
--
-- Returns one object per row: {row, status, messages, client_id, lead_id}, status one of
-- created (new client and lead), client_existed (a lead for a client already there), skipped (the
-- same lead already exists) and error. Ids are null in a dry run.

create function app.import_leads(p_rows jsonb, p_dry_run boolean) returns jsonb
language plpgsql security definer set search_path = ''
as $$
declare
  v_org uuid := app.org_id();
  v_user uuid := auth.uid();
  v_country text;
  v_zone text;
  v_note_type uuid;
  v_today date;
  r jsonb;
  v_results jsonb := '[]'::jsonb;
  v_row integer;
  v_status text;
  v_messages jsonb;
  v_client uuid;
  v_client_name text;
  v_lead uuid;
  v_stage uuid;
  v_stage_kind text;
  v_agent uuid;
  v_unit uuid;
  v_unit_dev uuid;
  v_dev uuid;
  v_created_on date;
  v_note_on date;
  v_created_at timestamptz;
  v_note_at timestamptz;
  v_detail text;
begin
  if v_org is null or not app.is_admin() then
    raise exception 'Solo un admin puede importar' using errcode = '42501';
  end if;
  if jsonb_typeof(p_rows) is distinct from 'array' then
    raise exception 'rows must be an array' using errcode = '22023';
  end if;
  perform pg_advisory_xact_lock(hashtextextended('import_leads:' || v_org::text, 0));

  select o.phone_country into v_country from public.organizations o where o.id = v_org;
  v_zone := case v_country
    when '595' then 'America/Asuncion'
    when '54' then 'America/Argentina/Buenos_Aires'
    when '55' then 'America/Sao_Paulo'
    else 'America/Asuncion'
  end;
  v_today := (now() at time zone v_zone)::date;
  select t.id into v_note_type from public.interaction_types t where t.org_id = v_org and t.key = 'nota';

  begin
    for r in select value from jsonb_array_elements(p_rows) loop
      v_row := (r ->> 'row')::integer;
      v_messages := '[]'::jsonb;
      v_client := null;
      v_lead := null;
      begin
        -- What the row points to, by name, email or code, within the organization.
        v_stage := null;
        v_stage_kind := null;
        if r ->> 'stage' is not null then
          select s.id, s.kind into v_stage, v_stage_kind from public.stages s
          where s.org_id = v_org and lower(s.name) = lower(r ->> 'stage');
          if v_stage is null then
            raise exception 'Etapa «%»: no existe en esta inmobiliaria', r ->> 'stage' using errcode = '23514';
          end if;
        else
          select s.id, s.kind into v_stage, v_stage_kind from public.stages s
          where s.org_id = v_org order by s.position limit 1;
        end if;
        if r ->> 'lost_reason' is not null and v_stage_kind is distinct from 'lost' then
          raise exception 'El motivo de pérdida va solo con una etapa de pérdida' using errcode = '23514';
        end if;

        v_agent := null;
        if r ->> 'agent_email' is not null then
          select p.id into v_agent from public.profiles p
          join public.memberships m on m.user_id = p.id and m.org_id = v_org and m.active
          where lower(p.email) = lower(r ->> 'agent_email');
          if v_agent is null then
            raise exception 'Asesor %: no es un miembro activo de la inmobiliaria', r ->> 'agent_email'
              using errcode = '23514';
          end if;
        end if;

        v_unit := null;
        v_unit_dev := null;
        if r ->> 'unit_code' is not null then
          select u.id, u.development_id into v_unit, v_unit_dev from public.units u
          where u.org_id = v_org and lower(u.code) = lower(r ->> 'unit_code');
          if v_unit is null then
            raise exception 'Unidad %: no está en el catálogo', r ->> 'unit_code' using errcode = '23514';
          end if;
        end if;
        v_dev := null;
        if r ->> 'development' is not null then
          select d.id into v_dev from public.developments d
          where d.org_id = v_org and lower(d.name) = lower(r ->> 'development');
          if v_dev is null then
            raise exception 'Desarrollo «%»: no está en el catálogo', r ->> 'development' using errcode = '23514';
          end if;
          if v_unit is not null and v_unit_dev is distinct from v_dev then
            raise exception 'La unidad % no es del desarrollo «%»', r ->> 'unit_code', r ->> 'development'
              using errcode = '23514';
          end if;
        end if;  -- with a unit alone the lead keeps development_id null, as POST /leads does

        -- Dates: a day in the organization's country, never later than now.
        v_created_on := (r ->> 'created_on')::date;
        v_note_on := (r ->> 'note_on')::date;
        if v_created_on > v_today then
          raise exception 'Fecha de consulta: no puede ser futura' using errcode = '23514';
        end if;
        if v_note_on > v_today then
          raise exception 'Fecha de la última nota: no puede ser futura' using errcode = '23514';
        end if;
        if v_note_on is not null and r ->> 'note' is null then
          raise exception 'Hay fecha de la última nota pero no la nota' using errcode = '23514';
        end if;
        if v_note_on < v_created_on then
          raise exception 'Fecha de la última nota: no puede ser anterior a la de la consulta' using errcode = '23514';
        end if;
        v_created_at := least(coalesce((v_created_on + time '12:00') at time zone v_zone, now()), now());
        v_note_at := greatest(least(coalesce((v_note_on + time '12:00') at time zone v_zone, now()), now()), v_created_at);

        -- The client: the same phone is the same client (also one created by an earlier row).
        select c.id, c.name into v_client, v_client_name from public.clients c
        where c.org_id = v_org and c.phone_normalized = app.normalize_phone(r ->> 'phone', v_country);
        if v_client is null then
          insert into public.clients (org_id, name, phone, email, notes)
          values (v_org, r ->> 'name', r ->> 'phone', r ->> 'email', r ->> 'client_notes')
          returning id into v_client;
          v_status := 'created';
        else
          v_status := 'client_existed';
          if lower(v_client_name) <> lower(r ->> 'name') then
            v_messages := v_messages || to_jsonb(format(
              'El cliente ya existía como «%s»: se mantiene ese nombre', v_client_name));
          end if;
          -- The same lead (client, property and operation) is not imported twice. The property is the
          -- unit when there is one (whatever development the lead names), else the development.
          if exists (
            select 1 from public.leads l
            where l.org_id = v_org and l.client_id = v_client and l.operation = r ->> 'operation'
              and case when v_unit is not null then l.unit_id = v_unit
                       else l.unit_id is null and l.development_id is not distinct from v_dev end
          ) then
            v_status := 'skipped';
            v_messages := v_messages || to_jsonb('Ya existe esta consulta para este cliente'::text);
          end if;
        end if;

        if v_status <> 'skipped' then
          insert into public.leads (
            org_id, client_id, unit_id, development_id, channel, operation, stage_id,
            assigned_agent_id, lost_reason, created_via, created_by, created_at, updated_at
          ) values (
            v_org, v_client, v_unit, v_dev, r ->> 'channel', r ->> 'operation', v_stage,
            v_agent, r ->> 'lost_reason', 'import', v_user, v_created_at, now()
          ) returning id into v_lead;
          if r ->> 'note' is not null then
            insert into public.interactions (org_id, lead_id, type_id, body, author_id, occurred_at)
            values (v_org, v_lead, v_note_type, r ->> 'note', v_user, v_note_at);
          end if;
        end if;
      exception
        -- Only this function's own checks and the triggers' (written in Spanish for the user) show their
        -- message; anything else from the database is logged and reported in general terms.
        when sqlstate '23514' or sqlstate '23503' then
          v_status := 'error';
          v_messages := jsonb_build_array(sqlerrm);
          v_client := null;
          v_lead := null;
        when sqlstate '23505' then
          get stacked diagnostics v_detail = message_text;
          raise log 'import_leads: row % hit a unique constraint: %', v_row, v_detail;
          v_status := 'error';
          v_messages := jsonb_build_array('Otro pedido cargó este cliente o esta consulta al mismo tiempo; volvé a importar'::text);
          v_client := null;
          v_lead := null;
        when others then
          get stacked diagnostics v_detail = message_text;
          raise log 'import_leads: row % failed: % (%)', v_row, v_detail, sqlstate;
          v_status := 'error';
          v_messages := jsonb_build_array('No se pudo importar esta fila'::text);
          v_client := null;
          v_lead := null;
      end;
      v_results := v_results || jsonb_build_object(
        'row', v_row, 'status', v_status, 'messages', v_messages,
        'client_id', case when p_dry_run then null else v_client end,
        'lead_id', case when p_dry_run then null else v_lead end
      );
    end loop;
    if p_dry_run then
      raise exception 'dry run' using errcode = 'P0D01';  -- undoes every row; the results stay
    end if;
  exception when sqlstate 'P0D01' then
    null;
  end;
  return v_results;
end
$$;

revoke execute on function app.import_leads(jsonb, boolean) from public, anon;
grant execute on function app.import_leads(jsonb, boolean) to authenticated, service_role;
