-- Every organization gets a row for every module, `ai_assistant` included (it was added after
-- create_organization, so new organizations had no row and turning it on with an UPDATE did nothing).
-- Same function as 20261205000300_phone_e164.sql with only the module list changed; `create or
-- replace` keeps its grants. Existing organizations get the rows they lack, off.

create or replace function app.create_organization(p_slug text, p_name text, p_branding jsonb, p_phone_country text default null)
returns uuid
language plpgsql security definer set search_path = ''
as $$
declare
  v_org uuid;
begin
  if p_branding is null or p_branding ->> 'display_name' is null
     or p_branding ->> 'primary' is null or p_branding ->> 'primary_ink' is null then
    raise exception 'branding needs display_name, primary and primary_ink' using errcode = '23514';
  end if;

  insert into public.organizations (slug, name, settings, phone_country)
  values (lower(p_slug), p_name, jsonb_build_object('branding', p_branding), p_phone_country)
  returning id into v_org;

  insert into public.stages (org_id, name, position, kind)
  select v_org, s.name, s.pos, s.kind
  from (values
    ('Nuevo', 0, 'open'),
    ('Contactado', 1, 'open'),
    ('Visita agendada', 2, 'open'),
    ('Visita hecha', 3, 'open'),
    ('Oferta', 4, 'open'),
    ('Cerrado', 5, 'won'),
    ('Perdido', 6, 'lost')
  ) as s (name, pos, kind);

  insert into public.interaction_types (org_id, key, name, position, fields, system)
  select v_org, t.key, t.name, t.pos, t.fields, t.system
  from (values
    ('nota', 'Nota', 0, 'none', false),
    ('llamada', 'Llamada', 1, 'none', false),
    ('mensaje', 'Mensaje', 2, 'none', false),
    ('visita', 'Visita', 3, 'none', false),
    ('presupuesto', 'Presupuesto', 4, 'amount', false),
    ('financiacion', 'Financiación', 5, 'financing', false),
    ('oferta', 'Oferta', 6, 'amount', false),
    ('cambio_etapa', 'Cambio de etapa', 7, 'stage_change', true),
    ('reasignacion', 'Cambio de asesor', 8, 'assignment', true)
  ) as t (key, name, pos, fields, system);

  insert into public.organization_modules (org_id, module_key, enabled)
  select v_org, k, false
  from unnest(array['aguavista', 'chatbot', 'meta_inbox', 'public_lots', 'ai_assistant']) as k;

  return v_org;
end
$$;

insert into public.organization_modules (org_id, module_key, enabled)
select o.id, k, false
from public.organizations o
cross join unnest(array['aguavista', 'chatbot', 'meta_inbox', 'public_lots', 'ai_assistant']) as k
on conflict (org_id, module_key) do nothing;
