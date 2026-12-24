-- Demo organization «Inmobiliaria Río Claro»: a fictitious agency with its own brand and example data,
-- to show the product to other agencies and to run QA (also the second organization of the isolation
-- tests). Nothing in it comes from a real customer: names, phones and prices are made up.
--
-- - The organization is created with app.create_organization, the same function the onboarding
--   script uses, so it gets the same stages, interaction types and module rows. Every module stays
--   off: no Aguavista (nor any other) in this one.
-- - Run it as the table owner (the project's database URL, or the SQL editor): it sets historic dates
--   that a signed-in user's request cannot.
-- - It can run again. Once the organization has clients it loads nothing else; the last block only
--   hands the demo leads to the demo admin and agent, so run it again once both exist. See supabase/README.md → Organización demo.
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f supabase/demo/seed-rioclaro.sql

do $seed$
declare
  v_org uuid;
  st jsonb;        -- stage name -> id
  ty jsonb;        -- interaction type key -> id
  dev jsonb := '{}'::jsonb;
  unit jsonb := '{}'::jsonb;
  cli jsonb := '{}'::jsonb;
  r record;
  v_id uuid;
begin
  select id into v_org from public.organizations where slug = 'rioclaro';
  if v_org is null then
    v_org := app.create_organization(
      'rioclaro', 'Inmobiliaria Río Claro',
      jsonb_build_object('display_name', 'Río Claro', 'primary', '#2F6F5E', 'primary_ink', '#FFFFFF', 'nav_style', 'light'),
      '54');
  end if;

  if exists (select 1 from public.clients where org_id = v_org) then
    raise notice 'Río Claro ya tiene clientes: no se carga nada más.';
    return;
  end if;

  select jsonb_object_agg(name, id) into st from public.stages where org_id = v_org;
  select jsonb_object_agg(key, id) into ty from public.interaction_types where org_id = v_org;

  -- ───────── catalog ─────────
  for r in select * from (values
    ('torres', 'Torres del Parque', 'Posadas', 'Av. Costanera 1200', 'En construcción',
     'Dos torres de departamentos de 1 y 2 dormitorios frente a la costanera, con cochera y amenities.', 'Anticipo 30 % y 24 cuotas en dólares.'),
    ('lapachos', 'Loteo Los Lapachos', 'Garupá', 'Ruta 12 km 8', 'Lotes con servicios',
     'Loteo abierto de lotes de 300 a 450 m² con luz y agua.', 'Anticipo 20 % y hasta 36 cuotas en dólares.'),
    ('miradores', 'Casas del Mirador', 'Posadas', 'Calle 14 esq. Rucci', 'Entregado',
     'Ocho casas de 3 dormitorios en un barrio cerrado, listas para mudarse.', null)
  ) as d (k, name, city, address, status, description, financing) loop
    insert into public.developments (org_id, name, city, address, status, description, financing)
    values (v_org, r.name, r.city, r.address, r.status, r.description, r.financing) returning id into v_id;
    dev := dev || jsonb_build_object(r.k, v_id);
  end loop;

  for r in select * from (values
    ('TP-A-302', 'Depto 2 dorm. piso 3 torre A', 'departamento', 'venta', 'disponible', 'Posadas', 68, 92000, 'USD', 'torres'),
    ('TP-A-504', 'Depto 1 dorm. piso 5 torre A', 'departamento', 'venta', 'reservado', 'Posadas', 45, 64000, 'USD', 'torres'),
    ('TP-B-101', 'Depto 2 dorm. planta baja torre B', 'departamento', 'venta', 'disponible', 'Posadas', 72, 98000, 'USD', 'torres'),
    ('TP-B-801', 'Depto 2 dorm. piso 8 torre B con vista al río', 'departamento', 'venta', 'vendido', 'Posadas', 74, 115000, 'USD', 'torres'),
    ('LL-M2-L07', 'Lote 7 manzana 2 — 360 m²', 'lote', 'venta', 'disponible', 'Garupá', 360, 18500, 'USD', 'lapachos'),
    ('LL-M2-L08', 'Lote 8 manzana 2 — 360 m²', 'lote', 'venta', 'vendido', 'Garupá', 360, 18500, 'USD', 'lapachos'),
    ('LL-M3-L02', 'Lote 2 manzana 3 — 450 m² esquina', 'lote', 'venta', 'disponible', 'Garupá', 450, 24000, 'USD', 'lapachos'),
    ('LL-M3-L11', 'Lote 11 manzana 3 — 300 m²', 'lote', 'venta', 'reservado', 'Garupá', 300, 15500, 'USD', 'lapachos'),
    ('CM-03', 'Casa 3 dorm. N.º 3', 'casa', 'venta', 'disponible', 'Posadas', 128, 135000, 'USD', 'miradores'),
    ('CM-06', 'Casa 3 dorm. N.º 6 con pileta', 'casa', 'venta', 'disponible', 'Posadas', 140, 149000, 'USD', 'miradores'),
    ('RC-118', 'Casa 3 dorm. barrio Villa Sarita', 'casa', 'alquiler', 'disponible', 'Posadas', 140, 650000, 'ARS', null),
    ('RC-121', 'Departamento 1 dorm. centro', 'departamento', 'alquiler', 'disponible', 'Posadas', 42, 380000, 'ARS', null),
    ('RC-130', 'Local sobre Av. Mitre', 'local', 'alquiler', 'vendido', 'Posadas', 60, 520000, 'ARS', null)
  ) as u (code, title, kind, operation, status, city, area, price, currency, dev_key) loop
    insert into public.units (org_id, development_id, code, title, kind, operation, status, city, area_m2, price, currency)
    values (v_org, (dev ->> r.dev_key)::uuid, r.code, r.title, r.kind, r.operation,
            r.status, r.city, r.area, r.price, r.currency)
    returning id into v_id;
    unit := unit || jsonb_build_object(r.code, v_id);
  end loop;

  -- ───────── clients ─────────
  for r in select * from (values
    ('c01', 'Jorge Ramírez', '+54 376 455 1001', 'jorge@example.com', null, 52),
    ('c02', 'Silvia Méndez', '+54 376 455 1002', null, 'Busca lote para construir', 47),
    ('c03', 'Marcos Benítez', '+54 376 455 1003', null, null, 40),
    ('c04', 'Lucía Fernández', '+54 376 455 1004', 'lucia@example.com', 'Viene de Buenos Aires, quiere invertir', 38),
    ('c05', 'Ramón Giménez', '+54 376 455 1005', null, null, 33),
    ('c06', 'Carolina Duarte', '+54 376 455 1006', 'carolina@example.com', 'Primera vivienda, pareja con un hijo', 30),
    ('c07', 'Pedro Acosta', '+54 376 455 1007', null, null, 26),
    ('c08', 'Nora Villalba', '+54 376 455 1008', 'nora@example.com', 'Busca alquiler por traslado laboral', 22),
    ('c09', 'Julio Ortiz', '+54 376 455 1009', null, null, 18),
    ('c10', 'Elena Báez', '+54 376 455 1010', 'elena@example.com', null, 12),
    ('c11', 'Tomás Rojas', '+54 376 455 1011', null, 'Quiere un local para su rubro', 8),
    ('c12', 'Gladys Samaniego', '+54 376 455 1012', null, 'Pregunta por lotes chicos', 3)
  ) as c (k, name, phone, email, notes, days_ago) loop
    insert into public.clients (org_id, name, phone, email, notes, created_at, updated_at)
    values (v_org, r.name, r.phone, r.email, r.notes, now() - make_interval(days => r.days_ago), now() - make_interval(days => r.days_ago))
    returning id into v_id;
    cli := cli || jsonb_build_object(r.k, v_id);
  end loop;

  -- ───────── leads and their history ─────────
  -- One block per lead: (client, unit code or development, channel, operation, final stage, lost reason,
  -- days ago it arrived), then its interactions: (type, days ago, text, details).
  declare
    l record;
    lead_id uuid;
    h jsonb;
    prev text;
    step text;
    lead_defs jsonb := '[
      {"c":"c01","unit":"TP-A-302","channel":"instagram","op":"compra","stage":"Oferta","days":52,"h":[
        {"t":"mensaje","d":52,"b":"Consultó por el depto de la torre A desde un anuncio de Instagram."},
        {"t":"llamada","d":50,"b":"Se le explicaron la financiación y las fechas de entrega."},
        {"s":"Contactado","d":50},
        {"t":"visita","d":44,"b":"Recorrió el showroom y vio la maqueta."},
        {"s":"Visita hecha","d":44},
        {"t":"presupuesto","d":40,"b":"Presupuesto con anticipo del 30 %.","x":{"amount":92000,"currency":"USD"}},
        {"t":"oferta","d":9,"b":"Ofreció 88.000 dólares al contado.","x":{"amount":88000,"currency":"USD"}},
        {"s":"Oferta","d":9}]},
      {"c":"c02","dev":"lapachos","channel":"whatsapp","op":"compra","stage":"Nuevo","days":47,"h":[
        {"t":"mensaje","d":47,"b":"Escribió por WhatsApp preguntando por lotes en Garupá."}]},
      {"c":"c03","unit":"RC-118","channel":"web","op":"alquiler","stage":"Visita agendada","days":40,"h":[
        {"t":"llamada","d":39,"b":"Quiere mudarse en enero. Se agendó la visita."},
        {"s":"Contactado","d":39},{"s":"Visita agendada","d":30}]},
      {"c":"c04","unit":"TP-B-801","channel":"referido","op":"compra","stage":"Cerrado","days":38,"h":[
        {"t":"nota","d":38,"b":"Referida por un cliente anterior. Busca invertir en dólares."},
        {"s":"Contactado","d":37},
        {"t":"visita","d":34,"b":"Vio la unidad con vista al río."},
        {"s":"Visita hecha","d":34},
        {"t":"financiacion","d":30,"b":"Plan en 24 cuotas.","x":{"plan_name":"24 cuotas en dólares","down_payment":34500,"installments":24,"installment":3350,"currency":"USD"}},
        {"t":"oferta","d":27,"b":"Aceptó el precio de lista.","x":{"amount":115000,"currency":"USD"}},
        {"s":"Oferta","d":27},{"s":"Cerrado","d":20}]},
      {"c":"c05","unit":"RC-121","channel":"facebook","op":"alquiler","stage":"Contactado","days":33,"h":[
        {"t":"mensaje","d":33,"b":"Pidió fotos y el valor de las expensas."},
        {"s":"Contactado","d":32}]},
      {"c":"c06","unit":"CM-03","channel":"whatsapp","op":"compra","stage":"Visita hecha","days":30,"h":[
        {"t":"llamada","d":29,"b":"Pareja con un hijo, primera vivienda. Tiene crédito preaprobado."},
        {"s":"Contactado","d":29},
        {"t":"visita","d":21,"b":"Visitaron la casa y quedaron muy conformes. Quieren ver la 6, con pileta."},
        {"s":"Visita hecha","d":21},
        {"t":"nota","d":4,"b":"Falta que el banco confirme el monto del crédito."}]},
      {"c":"c07","unit":"LL-M2-L08","channel":"otro","op":"compra","stage":"Perdido","lost":"Compró otro lote en el loteo de al lado.","days":26,"h":[
        {"t":"llamada","d":25,"b":"Preguntó por el lote 8. Ya estaba vendido."},
        {"s":"Contactado","d":25},{"s":"Perdido","d":24}]},
      {"c":"c08","unit":"RC-121","channel":"instagram","op":"alquiler","stage":"Visita agendada","days":22,"h":[
        {"t":"mensaje","d":22,"b":"Necesita alquilar desde el 1 de febrero."},
        {"s":"Contactado","d":21},{"s":"Visita agendada","d":6}]},
      {"c":"c09","unit":"LL-M3-L11","channel":"whatsapp","op":"compra","stage":"Oferta","days":18,"h":[
        {"t":"llamada","d":17,"b":"Interesado en el lote chico. Pidió plan de cuotas."},
        {"s":"Contactado","d":17},
        {"t":"visita","d":12,"b":"Recorrió el loteo con el asesor."},
        {"s":"Visita hecha","d":12},
        {"t":"financiacion","d":8,"b":"Plan en 36 cuotas.","x":{"plan_name":"36 cuotas en dólares","down_payment":3100,"installments":36,"installment":380,"currency":"USD"}},
        {"t":"oferta","d":5,"b":"Reservó el lote con una seña.","x":{"amount":1500,"currency":"USD"}},
        {"s":"Oferta","d":5}]},
      {"c":"c10","dev":"torres","channel":"web","op":"compra","stage":"Nuevo","days":12,"h":[
        {"t":"nota","d":12,"b":"Dejó sus datos en el formulario de la web."}]},
      {"c":"c11","unit":"RC-130","channel":"referido","op":"alquiler","stage":"Perdido","lost":"El local ya estaba alquilado.","days":8,"h":[
        {"t":"llamada","d":7,"b":"Quería el local de Av. Mitre; ya está ocupado."},
        {"s":"Contactado","d":7},{"s":"Perdido","d":6}]},
      {"c":"c12","unit":"LL-M3-L02","channel":"facebook","op":"compra","stage":"Nuevo","days":3,"h":[
        {"t":"mensaje","d":3,"b":"Preguntó por lotes de menos de 400 m²."}]},
      {"c":"c01","unit":"CM-06","channel":"whatsapp","op":"compra","stage":"Contactado","days":15,"h":[
        {"t":"nota","d":15,"b":"Además del depto, mira una casa para su hermano."},
        {"s":"Contactado","d":14}]}
    ]'::jsonb;
  begin
    for l in select * from jsonb_array_elements(lead_defs) as e (v) loop
      insert into public.leads (org_id, client_id, unit_id, development_id, channel, operation, stage_id,
                                assigned_agent_id, created_via, created_at, updated_at)
      values (v_org, (cli ->> (l.v ->> 'c'))::uuid,
              (unit ->> (l.v ->> 'unit'))::uuid, (dev ->> (l.v ->> 'dev'))::uuid,
              l.v ->> 'channel', l.v ->> 'op', (st ->> 'Nuevo')::uuid, null, 'formulario',
              now() - make_interval(days => (l.v ->> 'days')::int),
              now() - make_interval(days => (l.v ->> 'days')::int))
      returning id into lead_id;

      prev := 'Nuevo';
      for h in select * from jsonb_array_elements(l.v -> 'h') loop
        if h -> 's' is not null then
          step := h ->> 's';
          insert into public.interactions (org_id, lead_id, type_id, details, occurred_at)
          values (v_org, lead_id, (ty ->> 'cambio_etapa')::uuid,
                  jsonb_build_object('from_stage_id', st ->> prev, 'to_stage_id', st ->> step),
                  now() - make_interval(days => (h ->> 'd')::int, hours => 1));
          prev := step;
        else
          insert into public.interactions (org_id, lead_id, type_id, body, details, occurred_at)
          values (v_org, lead_id, (ty ->> (h ->> 't'))::uuid, h ->> 'b', coalesce(h -> 'x', '{}'::jsonb),
                  now() - make_interval(days => (h ->> 'd')::int));
        end if;
      end loop;

      -- The stage is set last with the stage-change trigger off: the history above already tells it.
      alter table public.leads disable trigger leads_stage_changed;
      update public.leads set stage_id = (st ->> (l.v ->> 'stage'))::uuid,
                              lost_reason = l.v ->> 'lost'
      where id = lead_id;
      alter table public.leads enable trigger leads_stage_changed;
    end loop;
  end;
end
$seed$;

-- Hand the demo leads to the organization's active members: the leads of the odd-numbered clients to the
-- first admin, the others to the first agent. It only does it once both exist (with only the admin, all
-- would go to them and the agent would later find nothing left to receive), so run it again after the demo
-- admin and the demo agent are in. Only leads that have no assignee, so it is safe to run again. It is not a
-- reassignment made by someone, so it leaves no «Cambio de asesor» in the history.
do $assign$
begin
  alter table public.leads disable trigger leads_assignment_changed;
  with o as (select id from public.organizations where slug = 'rioclaro'),
  admin_user as (
    select m.user_id from public.memberships m, o
    where m.org_id = o.id and m.active and m.role = 'admin' order by m.created_at limit 1),
  agent_user as (
    select m.user_id from public.memberships m, o
    where m.org_id = o.id and m.active and m.role = 'agent' order by m.created_at limit 1)
  update public.leads l
  set assigned_agent_id = case when right(c.phone, 1)::int % 2 = 1 then (select user_id from admin_user)
                               else (select user_id from agent_user) end
  from public.clients c, o
  where l.org_id = o.id and c.id = l.client_id and l.assigned_agent_id is null
    and exists (select 1 from admin_user) and exists (select 1 from agent_user);
  alter table public.leads enable trigger leads_assignment_changed;
end
$assign$;
