import type { Branding, DailyEmailConfig, Channel, CreatedVia, ModuleKey, Operation, Role, UnitKind, UnitStatus } from "@/lib/api/types";

import { asset } from "@/lib/routing/base-path";

import solari from "./fixtures/solari.json";

/**
 * Mock database: the same tables the Supabase schema will have, every business row with
 * `org_id`. Two organizations so the tenant rules are exercised from day one:
 * - Solari Bienes Raíces: catalog surveyed from its website, the `aguavista` module on.
 * - Inmobiliaria Río Claro: fictitious demo organization, no optional modules.
 */
export const DB_VERSION = 10; // 7: the «Cambio de asesor» system type; 8: phone_country per organization; 9: the `ai_assistant` module for Solari; 10: the `reports` module for Solari

/** `phone_country`: calling code without "+" used to normalize client phones (organizations.phone_country). */
/** `settings.reports.daily_email` is organizations.settings -> reports -> daily_email (module `reports`). */
export type OrgRecord = {
  id: string;
  slug: string;
  name: string;
  branding: Branding;
  phone_country: string | null;
  settings?: { reports?: { daily_email?: DailyEmailConfig } };
};
export type ModuleRecord = { org_id: string; key: ModuleKey; enabled: boolean; config: Record<string, unknown> };
/** `active: false` is a membership that was turned off (the person left the agency). */
export type UserRecord = { id: string; org_id: string; name: string; email: string; role: Role; active?: boolean; avatar_path?: string | null };
export type UnitStatusChangeRecord = {
  org_id: string;
  unit_id: string;
  from_status: UnitRecord["status"];
  to_status: UnitRecord["status"];
  changed_by: string | null;
  changed_at: string;
};
export type StageRecord = { id: string; org_id: string; name: string; position: number; kind: "open" | "won" | "lost" };
export type ClientRecord = {
  id: string;
  org_id: string;
  name: string;
  phone: string;
  email: string | null;
  notes: string | null;
  created_at: string;
};
export type LeadRecord = {
  id: string;
  org_id: string;
  client_id: string;
  unit_id: string | null;
  development_id: string | null;
  channel: Channel;
  operation: Operation;
  stage_id: string;
  assigned_agent_id: string | null;
  created_via: CreatedVia;
  created_at: string;
  updated_at: string;
  last_interaction_at: string | null;
  /** Why it was lost; only while the stage is of kind `lost`. Leads saved before it existed lack it. */
  lost_reason?: string | null;
};
export type DevelopmentRecord = {
  id: string;
  org_id: string;
  name: string;
  city: string;
  address: string | null;
  status: string | null;
  description: string;
  financing: string | null;
  cover_url: string | null;
};
export type UnitRecord = {
  id: string;
  org_id: string;
  code: string;
  title: string;
  kind: UnitKind;
  operation: "venta" | "alquiler";
  status: UnitStatus;
  city: string;
  area_m2: number | null;
  price: number | null;
  currency: "USD" | "PYG" | "ARS";
  development_id: string | null;
  cover_url: string | null;
};

/** Module-owned table of `aguavista` (Solari only): where each unit sits on the master plan. */
export type AguavistaLotRecord = {
  org_id: string;
  unit_id: string;
  number: string;
  block: string;
  sector: string;
  front_m: number | null;
  features: string[];
  polygon: Array<[number, number]> | null;
  approximate: boolean;
};

export type InteractionFields = "none" | "amount" | "financing" | "stage_change" | "assignment";
export type InteractionTypeRecord = { id: string; org_id: string; key: string; name: string; position: number; fields: InteractionFields; system: boolean };
export type InteractionRecord = {
  id: string;
  org_id: string;
  lead_id: string;
  type_id: string;
  body: string | null;
  details: Record<string, unknown>;
  author_id: string | null;
  occurred_at: string;
  created_at: string;
};

export type MockDb = {
  version: number;
  organizations: OrgRecord[];
  organization_modules: ModuleRecord[];
  users: UserRecord[];
  stages: StageRecord[];
  clients: ClientRecord[];
  leads: LeadRecord[];
  developments: DevelopmentRecord[];
  units: UnitRecord[];
  aguavista_lots: AguavistaLotRecord[];
  /** Who changed the status of a unit and when, like the API's unit_status_changes. Optional: a db
   *  saved in the browser before it existed lacks it, and starts empty (no DB_VERSION bump). */
  unit_status_changes?: UnitStatusChangeRecord[];
  /** The demo's stand-in for the private Storage bucket `avatars`: path → data URL (lib/avatars.ts).
   *  Optional for the same reason as above. */
  avatars?: Record<string, string>;
  interaction_types: InteractionTypeRecord[];
  interactions: InteractionRecord[];
};

export const ORG_SOLARI = "org-solari";
export const ORG_DEMO = "org-rioclaro";

const DEFAULT_STAGES: Array<[string, string, StageRecord["kind"]]> = [
  ["st-new", "Nuevo", "open"],
  ["st-contacted", "Contactado", "open"],
  ["st-visit-scheduled", "Visita agendada", "open"],
  ["st-visit-done", "Visita hecha", "open"],
  ["st-offer", "Oferta", "open"],
  ["st-won", "Cerrado", "won"],
  ["st-lost", "Perdido", "lost"],
];

/** What the organization onboarding script will do: default stages per organization. */
export const stagesFor = (org_id: string): StageRecord[] =>
  DEFAULT_STAGES.map(([key, name, kind], i) => ({ id: `${org_id}:${key}`, org_id, name, position: i, kind }));

const DEFAULT_INTERACTION_TYPES: Array<[string, string, InteractionFields, boolean]> = [
  ["nota", "Nota", "none", false],
  ["llamada", "Llamada", "none", false],
  ["mensaje", "Mensaje", "none", false],
  ["visita", "Visita", "none", false],
  ["presupuesto", "Presupuesto", "amount", false],
  ["financiacion", "Financiación", "financing", false],
  ["oferta", "Oferta", "amount", false],
  ["cambio_etapa", "Cambio de etapa", "stage_change", true],
  ["reasignacion", "Cambio de asesor", "assignment", true],
];

/** Also part of onboarding: the default interaction types, editable per organization later. */
export const interactionTypesFor = (org_id: string): InteractionTypeRecord[] =>
  DEFAULT_INTERACTION_TYPES.map(([key, name, fields, system], i) => ({ id: `${org_id}:it-${key}`, org_id, key, name, position: i, fields, system }));

/** Demo users. In production they are Supabase users with a membership. */
export const USERS: UserRecord[] = [
  { id: "usr-solari-admin", org_id: ORG_SOLARI, name: "Laura Benítez", email: "admin@solari.demo", role: "admin" },
  { id: "usr-solari-a1", org_id: ORG_SOLARI, name: "Carlos Ríos", email: "carlos@solari.demo", role: "agent" },
  { id: "usr-solari-a2", org_id: ORG_SOLARI, name: "Ana Sosa", email: "ana@solari.demo", role: "agent" },
  { id: "usr-rc-admin", org_id: ORG_DEMO, name: "Martín Duarte", email: "admin@rioclaro.demo", role: "admin" },
  { id: "usr-rc-a1", org_id: ORG_DEMO, name: "Paula Vera", email: "paula@rioclaro.demo", role: "agent" },
];

/** The surveyed leads are from Oct 2026: shift their dates so the newest one is from yesterday. */
const LATEST = Math.max(...solari.leads.map((l) => new Date(l.last_interaction_at ?? l.created_at).getTime()));
const shift = (iso: string | null) => (iso ? new Date(new Date(iso).getTime() + (Date.now() - 86_400_000 - LATEST)).toISOString() : null);

function solariRows(): Pick<MockDb, "clients" | "leads" | "developments" | "units"> {
  const agents = ["usr-solari-admin", "usr-solari-a1", "usr-solari-a2"];
  return {
    developments: solari.developments.map((d) => ({ ...d, org_id: ORG_SOLARI })),
    units: solari.units.map((u) => ({ ...u, org_id: ORG_SOLARI }) as UnitRecord),
    clients: solari.clients.map((c) => ({ ...c, org_id: ORG_SOLARI, created_at: shift(c.created_at)! })),
    leads: solari.leads.map(({ agent_index, ...l }) => ({
      ...l,
      created_at: shift(l.created_at)!,
      last_interaction_at: shift(l.last_interaction_at),
      org_id: ORG_SOLARI,
      channel: l.channel as Channel,
      operation: l.operation as Operation,
      created_via: l.created_via as CreatedVia,
      stage_id: `${ORG_SOLARI}:${l.stage_id}`,
      assigned_agent_id: agent_index === 0 && l.stage_id === "st-new" ? null : agents[agent_index],
      updated_at: shift(l.last_interaction_at ?? l.created_at)!,
    })),
  };
}

function demoRows(): Pick<MockDb, "clients" | "leads" | "developments" | "units"> {
  const o = ORG_DEMO;
  const developments: DevelopmentRecord[] = [
    { id: "rc-dev-1", org_id: o, name: "Torres del Parque", city: "Posadas", address: "Av. Costanera 1200", status: "En construcción", description: "Dos torres de departamentos de 1 y 2 dormitorios frente a la costanera.", financing: "Anticipo 30% y 24 cuotas en pesos.", cover_url: null },
    { id: "rc-dev-2", org_id: o, name: "Loteo Los Lapachos", city: "Garupá", address: "Ruta 12 km 8", status: "Lotes con servicios", description: "Loteo abierto de 60 lotes de 300 a 450 m² con luz y agua.", financing: null, cover_url: null },
  ];
  const units: UnitRecord[] = [
    { id: "rc-u-1", org_id: o, code: "TP-A-302", title: "Depto 2 dorm. piso 3 torre A", kind: "departamento", operation: "venta", status: "disponible", city: "Posadas", area_m2: 68, price: 92000, currency: "USD", development_id: "rc-dev-1", cover_url: null },
    { id: "rc-u-2", org_id: o, code: "TP-A-504", title: "Depto 1 dorm. piso 5 torre A", kind: "departamento", operation: "venta", status: "reservado", city: "Posadas", area_m2: 45, price: 64000, currency: "USD", development_id: "rc-dev-1", cover_url: null },
    { id: "rc-u-3", org_id: o, code: "LL-M2-L07", title: "Lote 7 manzana 2 — 360 m²", kind: "lote", operation: "venta", status: "disponible", city: "Garupá", area_m2: 360, price: 18500, currency: "USD", development_id: "rc-dev-2", cover_url: null },
    { id: "rc-u-4", org_id: o, code: "LL-M2-L08", title: "Lote 8 manzana 2 — 360 m²", kind: "lote", operation: "venta", status: "vendido", city: "Garupá", area_m2: 360, price: 18500, currency: "USD", development_id: "rc-dev-2", cover_url: null },
    { id: "rc-u-5", org_id: o, code: "RC-118", title: "Casa 3 dorm. barrio Villa Sarita", kind: "casa", operation: "alquiler", status: "disponible", city: "Posadas", area_m2: 140, price: 650000, currency: "ARS", development_id: null, cover_url: null },
  ];
  const clients: ClientRecord[] = [
    { id: "rc-cli-1", org_id: o, name: "Jorge Ramírez", phone: "+54 376 455 1001", email: "jorge@example.com", notes: null, created_at: "2026-11-10T13:00:00.000Z" },
    { id: "rc-cli-2", org_id: o, name: "Silvia Méndez", phone: "+54 376 455 1002", email: null, notes: "Busca lote para construir", created_at: "2026-11-15T15:30:00.000Z" },
    // Same phone as a Solari client: duplicates are per organization, so this is allowed.
    { id: "rc-cli-3", org_id: o, name: "Marcos B.", phone: solari.clients[0].phone, email: null, notes: null, created_at: "2026-11-18T12:00:00.000Z" },
  ];
  const leads: LeadRecord[] = [
    { id: "rc-lead-1", org_id: o, client_id: "rc-cli-1", unit_id: "rc-u-1", development_id: null, channel: "instagram", operation: "compra", stage_id: `${o}:st-contacted`, assigned_agent_id: "usr-rc-a1", created_via: "formulario", created_at: "2026-11-10T13:00:00.000Z", updated_at: "2026-11-20T10:00:00.000Z", last_interaction_at: "2026-11-20T10:00:00.000Z" },
    { id: "rc-lead-2", org_id: o, client_id: "rc-cli-2", unit_id: null, development_id: "rc-dev-2", channel: "whatsapp", operation: "compra", stage_id: `${o}:st-new`, assigned_agent_id: null, created_via: "formulario", created_at: "2026-11-15T15:30:00.000Z", updated_at: "2026-11-15T15:30:00.000Z", last_interaction_at: null },
    { id: "rc-lead-3", org_id: o, client_id: "rc-cli-3", unit_id: "rc-u-5", development_id: null, channel: "web", operation: "alquiler", stage_id: `${o}:st-visit-scheduled`, assigned_agent_id: "usr-rc-admin", created_via: "formulario", created_at: "2026-11-18T12:00:00.000Z", updated_at: "2026-11-22T09:00:00.000Z", last_interaction_at: "2026-11-22T09:00:00.000Z" },
  ];
  return { developments, units, clients, leads };
}

/** What happened with each seed lead, so the timeline is not empty in the demo. */
const STAGE_STORY: Record<string, Array<[string, string]>> = {
  "st-new": [],
  "st-contacted": [["llamada", "Primer contacto. Pidió precio y formas de pago."]],
  "st-visit-scheduled": [
    ["llamada", "Primer contacto. Le interesa conocer el lugar."],
    ["mensaje", "Le mandé fotos y ubicación. Agendamos visita para el sábado."],
  ],
  "st-visit-done": [
    ["mensaje", "Confirmó la visita por WhatsApp."],
    ["visita", "Recorrimos el lugar con la familia. Les gustó, quieren ver números."],
  ],
  "st-offer": [
    ["visita", "Visita hecha. Quiere financiar."],
    ["presupuesto", "Le pasé el presupuesto con el precio de lista."],
    ["oferta", "Ofreció un poco menos, pago contado del anticipo."],
  ],
  "st-won": [
    ["visita", "Segunda visita con el escribano."],
    ["nota", "Firmó la reserva. Coordinamos la boleta."],
  ],
  "st-lost": [["nota", "Compró en otro lado. Dejar para futuras novedades."]],
};

function seedInteractions(leads: LeadRecord[], units: UnitRecord[]): InteractionRecord[] {
  const rows: InteractionRecord[] = [];
  for (const l of leads) {
    let story = STAGE_STORY[l.stage_id.split(":")[1]] ?? [];
    // A last interaction must have an interaction behind it: the first inbound message.
    if (story.length === 0 && l.last_interaction_at) story = [["mensaje", `Consulta entrante por ${l.channel}: pidió más información.`]];
    if (story.length === 0) continue;
    const end = new Date(l.last_interaction_at ?? l.updated_at).getTime();
    const start = new Date(l.created_at).getTime();
    const unit = units.find((u) => u.id === l.unit_id);
    story.forEach(([key, body], i) => {
      // Spread the story between creation and the last interaction; the last one lands on it.
      const at = new Date(start + ((end - start) * (i + 1)) / story.length).toISOString();
      const details: Record<string, unknown> =
        (key === "presupuesto" || key === "oferta") && unit?.price
          ? { amount: key === "oferta" ? Math.round(unit.price * 0.93) : unit.price, currency: unit.currency }
          : {};
      rows.push({ id: `${l.id}-it-${i}`, org_id: l.org_id, lead_id: l.id, type_id: `${l.org_id}:it-${key}`, body, details, author_id: l.assigned_agent_id, occurred_at: at, created_at: at });
    });
  }
  return rows;
}

export function createSeed(): MockDb {
  return withAssetPaths(rawSeed());
}

/** Public files live under the base path on GitHub Pages. */
function withAssetPaths(db: MockDb): MockDb {
  return JSON.parse(JSON.stringify(db), (_k, v) => (typeof v === "string" && v.startsWith("/mock-storage/") ? asset(v) : v));
}

function rawSeed(): MockDb {
  const s = solariRows();
  const d = demoRows();
  return {
    version: DB_VERSION,
    organizations: [
      // Brand colors to confirm with each client; they live in organizations.settings, not in code.
      // Solari's identity, taken from the Oct demo: yellow on black, white logo on a dark menu.
      {
        id: ORG_SOLARI,
        slug: "solari",
        name: "Solari Bienes Raíces",
        branding: { display_name: "Solari", logo_url: null, logo_on_dark_url: "/mock-storage/org-solari/logo-blanco.png", nav_style: "dark", primary: "#FFD500", primary_ink: "#000000", accent: "#333333" },
        phone_country: "595",
      },
      { id: ORG_DEMO, slug: "rioclaro", name: "Inmobiliaria Río Claro", branding: { display_name: "Río Claro", logo_url: null, logo_on_dark_url: null, nav_style: "light", primary: "#2F6F5E", primary_ink: "#FFFFFF", accent: null }, phone_country: "54" },
    ],
    organization_modules: [
      {
        org_id: ORG_SOLARI,
        key: "aguavista",
        enabled: true,
        // The plan is data (fixtures/solari.json → aguavista_plan), shared with the catalog import.
        config: solari.aguavista_plan,
      },
      { org_id: ORG_SOLARI, key: "ai_assistant", enabled: true, config: {} },
      { org_id: ORG_SOLARI, key: "reports", enabled: true, config: {} },
    ],
    users: USERS,
    stages: [...stagesFor(ORG_SOLARI), ...stagesFor(ORG_DEMO)],
    clients: [...s.clients, ...d.clients],
    leads: [...s.leads, ...d.leads],
    developments: [...s.developments, ...d.developments],
    units: [...s.units, ...d.units],
    interaction_types: [...interactionTypesFor(ORG_SOLARI), ...interactionTypesFor(ORG_DEMO)],
    interactions: seedInteractions([...s.leads, ...d.leads], [...s.units, ...d.units]),
    aguavista_lots: solari.aguavista_lots.map(({ sample: _s, ...l }) => ({
      ...l,
      org_id: ORG_SOLARI,
      front_m: l.front_m ?? null,
      polygon: l.polygon as Array<[number, number]>,
    })),
  };
}
