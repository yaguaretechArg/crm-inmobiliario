import { delay, http, HttpResponse } from "msw";

import type {
  ActiveModule,
  AguavistaLot,
  Agent,
  ClientInput,
  ClientPatch,
  ClientSummary,
  DailyEmailConfig,
  Development,
  Interaction,
  InteractionInput,
  InteractionType,
  Lead,
  LeadInput,
  LeadPatch,
  LeadProposal,
  LeadProposalInput,
  MePatch,
  ModuleKey,
  PropertyRef,
  Unit,
} from "@/lib/api/types";

import { avatarPath } from "@/lib/avatars";

import { db, digitCount, newId, normalizePhone, nowIso, phoneFragment, save } from "./db";
import { dailySummary, defaultDailyEmail, todayIn } from "./reports";
import { badRow, checkRow, importRows, type ImportRow, type ImportRowResult } from "./lead-import";
import type { AguavistaLotRecord, ClientRecord, InteractionRecord, InteractionTypeRecord, LeadRecord, OrgRecord, UnitRecord, UserRecord } from "./seed";

/**
 * Mock of the FastAPI backend, answering docs/api/openapi-v1.yaml with the same rules:
 * - organization and role come from the token (`demo:<user_id>` here, Supabase JWT later);
 * - everything is filtered by org_id, and another organization's row is a 404;
 * - optional modules answer 404 when the organization does not have them on.
 */
export const API = "*/api/v1";

const latency = async () => {
  if (process.env.NODE_ENV !== "test") await delay(120 + Math.random() * 120);
};

export function problem(status: number, title: string, code: string, detail?: string) {
  return HttpResponse.json(
    { type: "about:blank", title, status, code, detail },
    { status, headers: { "Content-Type": "application/problem+json" } },
  );
}

const notFound = () => problem(404, "No lo encontramos", "not_found");

type Ctx = { user: UserRecord; org: OrgRecord };

/**
 * What the FastAPI dependency will do with the JWT claims: no valid token is 401; a valid
 * token without an active membership (left the agency, or Yaguaretech staff) is 403.
 */
function context(request: Request): Ctx | "no_membership" | null {
  const header = request.headers.get("Authorization") ?? "";
  const token = header.replace(/^Bearer\s+/i, "");
  let user: UserRecord | undefined;
  if (token.startsWith("demo:")) {
    user = db().users.find((u) => u.id === token.slice(5));
    if (!user) return null;
  } else {
    // A Supabase session (login with a real project, API still mocked): the email picks the
    // demo user. No signature check: this is the mock, the real API verifies the JWT.
    const claims = jwtClaims(token);
    if (!claims) return null;
    user = db().users.find((u) => u.email === String(claims.email ?? "").toLowerCase());
    // Like the database: no org_id claim (no active membership) sees nothing.
    if (!user || !claims.org_id) return "no_membership";
  }
  const org = db().organizations.find((o) => o.id === user.org_id);
  return org && user.active !== false ? { user, org } : "no_membership";
}

/** Payload of a JWT, unverified. Null if it is not one. */
function jwtClaims(token: string): Record<string, unknown> | null {
  const part = token.split(".")[1];
  if (!part) return null;
  try {
    const json = atob(part.replace(/-/g, "+").replace(/_/g, "/").padEnd(Math.ceil(part.length / 4) * 4, "="));
    const claims = JSON.parse(json) as unknown;
    return claims && typeof claims === "object" && !Array.isArray(claims) ? (claims as Record<string, unknown>) : null;
  } catch {
    return null;
  }
}

type Handler = (args: { request: Request; params: Record<string, string>; ctx: Ctx }) => Promise<Response> | Response;

/** Requires a session; every handler gets the tenant context. */
const authed =
  (fn: Handler) =>
  async ({ request, params }: { request: Request; params: Record<string, string | readonly string[] | undefined> }) => {
    await latency();
    const ctx = context(request);
    if (!ctx) return problem(401, "Tu sesión venció. Volvé a ingresar.", "unauthorized");
    if (ctx === "no_membership") return problem(403, "Tu usuario no tiene una inmobiliaria asignada. Pedíselo al admin.", "no_membership");
    return fn({ request, params: params as Record<string, string>, ctx });
  };

const activeModules = (org_id: string): ActiveModule[] =>
  db()
    .organization_modules.filter((m) => m.org_id === org_id && m.enabled)
    .map((m) => ({ key: m.key, config: m.config }));

export const hasModule = (org_id: string, key: ModuleKey) => activeModules(org_id).some((m) => m.key === key);

// ───────── module: reports ─────────

/** Module off is 404 for everyone (before the role is looked at); then only an admin passes. */
function reportsGate(ctx: Ctx): Response | null {
  if (!hasModule(ctx.org.id, "reports")) return notFound();
  return ctx.user.role === "admin" ? null : problem(403, "Solo un admin puede ver los reportes", "forbidden");
}

/** The saved config over the defaults. A recipient who is no longer an active admin is dropped on read (and would be on send); the mail reads as off if none is left. */
function dailyEmailOf(org: OrgRecord): DailyEmailConfig {
  const config = { ...defaultDailyEmail(org), ...org.settings?.reports?.daily_email };
  const admins = new Set(db().users.filter((u) => u.org_id === org.id && u.role === "admin" && u.active !== false).map((u) => u.id));
  const recipient_ids = config.recipient_ids.filter((id) => admins.has(id));
  // With nobody left to send to, it reads as off (saving it back as read is then valid).
  return { ...config, enabled: config.enabled && recipient_ids.length > 0, recipient_ids };
}

const validZone = (tz: string) => {
  try {
    new Intl.DateTimeFormat("en-US", { timeZone: tz });
    return true;
  } catch {
    return false;
  }
};

/** Same checks as the API (schemas.DailyEmailConfig): the cleaned config, or the error text for a 422. */
function cleanDailyEmail(org_id: string, body: Record<string, unknown> | null): DailyEmailConfig | string {
  const bad = "Revisá la configuración del mail diario";
  if (!body || typeof body !== "object" || Array.isArray(body)) return bad;
  const keys = ["enabled", "send_time", "timezone", "recipient_ids", "stale_after_days"];
  if (Object.keys(body).some((k) => !keys.includes(k)) || keys.some((k) => !(k in body))) return bad;
  const { enabled, send_time, timezone, recipient_ids, stale_after_days } = body;
  if (typeof enabled !== "boolean") return bad;
  if (typeof send_time !== "string" || !/^([01][0-9]|2[0-3]):[0-5][0-9]$/.test(send_time)) return "La hora de envío tiene que ser HH:MM";
  if (typeof timezone !== "string" || !validZone(timezone)) return "La zona horaria no es válida";
  if (!Number.isInteger(stale_after_days) || (stale_after_days as number) < 1 || (stale_after_days as number) > 30) return "Los días sin contacto van de 1 a 30";
  if (!Array.isArray(recipient_ids) || recipient_ids.length > 20 || recipient_ids.some((r) => typeof r !== "string") || new Set(recipient_ids).size !== recipient_ids.length) return bad;
  const admins = new Set(db().users.filter((u) => u.org_id === org_id && u.role === "admin" && u.active !== false).map((u) => u.id));
  if (recipient_ids.some((r) => !admins.has(r as string))) return "Los destinatarios tienen que ser admins de la inmobiliaria";
  if (enabled && recipient_ids.length === 0) return "Elegí al menos un destinatario para activar el mail";
  return { enabled, send_time, timezone, recipient_ids: recipient_ids as string[], stale_after_days: stale_after_days as number };
}

// ───────── shaping ─────────

function toMe(ctx: Ctx) {
  const u = ctx.user;
  return {
    user: { id: u.id, name: u.name, email: u.email, role: u.role, avatar_path: u.avatar_path ?? null },
    organization: { id: ctx.org.id, slug: ctx.org.slug, name: ctx.org.name, branding: ctx.org.branding },
    modules: activeModules(ctx.org.id),
  };
}

const toAgent = (u: UserRecord): Agent => ({ id: u.id, name: u.name, role: u.role, avatar_path: u.avatar_path ?? null });

function propertyRef(org_id: string, l: Pick<LeadRecord, "unit_id" | "development_id">): PropertyRef | null {
  if (l.unit_id) {
    const u = db().units.find((x) => x.id === l.unit_id && x.org_id === org_id);
    if (u) return { kind: "unit", id: u.id, label: u.title };
  }
  if (l.development_id) {
    const d = db().developments.find((x) => x.id === l.development_id && x.org_id === org_id);
    if (d) return { kind: "development", id: d.id, label: d.name };
  }
  return null;
}

function toLead(l: LeadRecord): Lead {
  const c = db().clients.find((x) => x.id === l.client_id)!;
  const agent = l.assigned_agent_id ? db().users.find((u) => u.id === l.assigned_agent_id) : undefined;
  return {
    id: l.id,
    client: { id: c.id, name: c.name, phone: c.phone },
    property: propertyRef(l.org_id, l),
    channel: l.channel,
    operation: l.operation,
    stage_id: l.stage_id,
    assigned_agent: agent ? toAgent(agent) : null,
    created_via: l.created_via,
    created_at: l.created_at,
    updated_at: l.updated_at,
    last_interaction_at: l.last_interaction_at,
    lost_reason: l.lost_reason ?? null,
  };
}

const toClient = ({ org_id: _org, ...c }: ClientRecord) => c;
const toUnit = ({ org_id: _org, ...u }: UnitRecord): Unit => u;

function toLot(l: AguavistaLotRecord): AguavistaLot | null {
  const u = db().units.find((x) => x.id === l.unit_id && x.org_id === l.org_id);
  if (!u) return null;
  const closed = new Set(db().stages.filter((s) => s.org_id === l.org_id && s.kind !== "open").map((s) => s.id));
  const open = db().leads.filter((x) => x.org_id === l.org_id && x.unit_id === u.id && !closed.has(x.stage_id)).length;
  return {
    unit_id: u.id,
    number: l.number,
    block: l.block,
    sector: l.sector,
    kind: u.kind === "lote" ? "lote" : "casa",
    area_m2: u.area_m2,
    front_m: l.front_m,
    price: u.price,
    currency: u.currency,
    status: u.status,
    features: l.features,
    polygon: l.polygon,
    approximate: l.approximate,
    open_lead_count: open,
    cover_url: u.cover_url,
    last_status_change: lastStatusChange(u.id),
  };
}

/** The last status change of a unit, as the API returns it (`by` is null without a user). */
function lastStatusChange(unitId: string): AguavistaLot["last_status_change"] {
  const changes = (db().unit_status_changes ?? []).filter((c) => c.unit_id === unitId);
  const last = changes[changes.length - 1];
  if (!last) return null;
  const user = last.changed_by ? db().users.find((x) => x.id === last.changed_by) : undefined;
  return { from_status: last.from_status, to_status: last.to_status, at: last.changed_at, by: user ? { id: user.id, name: user.name } : null };
}

function toClientSummary(c: ClientRecord): ClientSummary {
  const leads = db().leads.filter((l) => l.client_id === c.id && l.org_id === c.org_id);
  const closed = new Set(db().stages.filter((s) => s.org_id === c.org_id && s.kind !== "open").map((s) => s.id));
  const last = leads.map((l) => l.last_interaction_at ?? l.created_at).sort().at(-1) ?? null;
  return { ...toClient(c), lead_count: leads.length, open_lead_count: leads.filter((l) => !closed.has(l.stage_id)).length, last_activity_at: last };
}

function toDevelopment(org_id: string, d: { id: string; name: string; city: string; address: string | null; status: string | null; cover_url: string | null }): Development {
  const units = db().units.filter((u) => u.org_id === org_id && u.development_id === d.id);
  return { id: d.id, name: d.name, city: d.city, address: d.address, status: d.status, cover_url: d.cover_url, unit_count: units.length, available_count: units.filter((u) => u.status === "disponible").length };
}

const toInteractionType = ({ org_id: _org, ...t }: InteractionTypeRecord): InteractionType => t;

function toInteraction(i: InteractionRecord, withLead = false): Interaction {
  const t = db().interaction_types.find((x) => x.id === i.type_id)!;
  const author = i.author_id ? db().users.find((u) => u.id === i.author_id) : undefined;
  const lead = withLead ? db().leads.find((l) => l.id === i.lead_id) : undefined;
  return {
    id: i.id,
    lead_id: i.lead_id,
    lead_label: lead ? (propertyRef(lead.org_id, lead)?.label ?? null) : null,
    type: { id: t.id, key: t.key, name: t.name, fields: t.fields },
    body: i.body,
    details: i.details,
    author: author ? toAgent(author) : null,
    occurred_at: i.occurred_at,
    created_at: i.created_at,
  };
}

const newestFirst = (a: InteractionRecord, b: InteractionRecord) => b.occurred_at.localeCompare(a.occurred_at) || b.created_at.localeCompare(a.created_at);

const isNum = (v: unknown, min = 0) => typeof v === "number" && Number.isFinite(v) && v >= min;
const CURRENCIES = new Set(["USD", "PYG", "ARS"]);

/** Same checks as the API (schemas.InteractionInput): an object, nothing Postgres jsonb rejects, at most 4 KB. */
/** What Postgres cannot store in a text, like the API's `unstorable_text`: NUL or a lone surrogate
 * (encodeURIComponent throws on one). */
function unstorableText(text: string): boolean {
  if (text.includes("\u0000")) return true;
  try {
    encodeURIComponent(text);
    return false;
  } catch {
    return true;
  }
}

function detailsProblem(details: unknown): string | null {
  if (details === undefined || details === null) return null;
  if (typeof details !== "object" || Array.isArray(details)) return "Revisá los datos de la interacción";
  const unstorable = (v: unknown): boolean =>
    typeof v === "string" ? unstorableText(v) : Array.isArray(v) ? v.some(unstorable) : v !== null && typeof v === "object" ? Object.entries(v).some(([k, x]) => unstorable(k) || unstorable(x)) : false;
  if (unstorable(details)) return "Los datos tienen un carácter inválido";
  if (new TextEncoder().encode(JSON.stringify(details)).length > 4096) return "Los datos de la interacción son demasiado largos";
  return null;
}

/** `details` must match the type's `fields`; returns the cleaned object or an error text. */
function cleanDetails(t: InteractionTypeRecord, d: Record<string, unknown> = {}): Record<string, unknown> | string {
  if (t.fields === "none") return {};
  if (!CURRENCIES.has(d.currency as string)) return "Elegí la moneda";
  if (t.fields === "amount") return isNum(d.amount, 1) ? { amount: d.amount, currency: d.currency } : "Cargá un monto mayor a cero";
  if (t.fields === "financing") {
    if (!isNum(d.down_payment) || !isNum(d.installments, 1) || !isNum(d.installment, 1)) return "Completá anticipo, cantidad de cuotas y valor de la cuota";
    return { plan_name: typeof d.plan_name === "string" && d.plan_name.trim() ? d.plan_name.trim() : null, down_payment: d.down_payment, installments: Math.round(d.installments as number), installment: d.installment, currency: d.currency };
  }
  return "Tipo inválido";
}

/** Same write path the API uses for user and system entries; keeps last_interaction_at current
 *  (except for a reassignment, which is not contact with the client). */
function logInteraction(lead: LeadRecord, type_key: string, fields: Omit<InteractionRecord, "id" | "org_id" | "lead_id" | "type_id" | "created_at">): InteractionRecord {
  const type = db().interaction_types.find((t) => t.org_id === lead.org_id && t.key === type_key)!;
  const row: InteractionRecord = { id: newId("int"), org_id: lead.org_id, lead_id: lead.id, type_id: type.id, created_at: nowIso(), ...fields };
  db().interactions.push(row);
  if (type.fields !== "assignment" && (!lead.last_interaction_at || row.occurred_at > lead.last_interaction_at)) lead.last_interaction_at = row.occurred_at;
  return row;
}

/** {id, name} of an agent for the reassignment history (kept even after they leave; name null if the user is gone), like app.agent_ref. */
const agentRef = (id: string | null) => (id ? { id, name: db().users.find((x) => x.id === id)?.name ?? null } : null);

/** A blank id means none, as in the API (`""` would slip past filters that look for null). */
const blankToNull = (v: string | null | undefined) => (typeof v === "string" ? v.trim() || null : v);
/** A text field (an id, a name) that is not text, e.g. a number: the API answers 422 with its
 *  generic title. Checked before any string method runs on the body. */
const notText = (body: object, keys: string[]) =>
  keys.some((k) => {
    const v = (body as Record<string, unknown>)[k];
    return v !== undefined && v !== null && typeof v !== "string";
  });
const LEAD_IDS = ["unit_id", "development_id", "stage_id", "assigned_agent_id", "lost_reason"];
const CLIENT_TEXT = ["name", "phone", "email", "notes"];
const INVALID_BODY = () => problem(422, "Revisá los datos enviados", "invalid");

/** An active member of the organization (same rule as the leads trigger in the database). */
const isAssignable = (org_id: string, user_id: string) => db().users.some((u) => u.id === user_id && u.org_id === org_id && u.active !== false);

/** Lower case without accents, like the API's app.fold (unaccent): "Ñandutí" -> "nanduti". NFD splits a
 * letter from its accent and the combining marks are dropped. Letters unaccent maps on its own table
 * (ø, ł, ß…) stay as they are here: not in Spanish or Portuguese names. */
const fold = (text: string) => text.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
const includes = (hay: string | null | undefined, q: string) => fold(hay ?? "").includes(fold(q));

// Same text rules and messages as the API: stripped, no NUL, at most the contract's maxLength.
const TEXT_LIMITS: Record<string, [label: string, max: number]> = {
  name: ["Nombre", 200],
  phone: ["Teléfono", 30],
  email: ["Email", 254],
  notes: ["Notas", 5000],
  note: ["Nota", 5000],
  body: ["Texto", 5000],
  lost_reason: ["Motivo", 500],
  avatar_path: ["Foto", 200],
  q: ["Búsqueda", 200],
  city: ["Ciudad", 200],
};
function badText(fields: Record<string, unknown>) {
  for (const [key, value] of Object.entries(fields)) {
    if (typeof value !== "string") continue;
    const [label, max] = TEXT_LIMITS[key];
    const text = value.trim();
    if (unstorableText(text)) return problem(422, `${label}: tiene un carácter inválido`, "invalid", key);
    // Code points, like the contract's maxLength and the API (an emoji is 1, not 2 UTF-16 units).
    if ([...text].length > max) return problem(422, `${label}: hasta ${max} caracteres`, "invalid", key);
  }
  return null;
}
// A moment with its zone, the same pattern as the API (api/src/crm_api/leads_sql.py, MOMENT): seconds
// and fractions optional, Z or an offset required. The date itself must exist (no 2026-02-30).
const MOMENT = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2})(?:\.\d{1,6})?)?(?:Z|[+-]([01]\d|2[0-3]):([0-5]\d))$/;
function badMoment(value: string | null, key: string, label: string) {
  if (value === null) return null;
  const m = MOMENT.exec(value);
  const ok =
    m !== null &&
    (() => {
      const [y, mo, d, h, mi, s, oh, om] = m.slice(1).map((v) => (v === undefined ? 0 : Number(v)));
      // setUTCFullYear, not Date.UTC: Date.UTC reads a year from 0 to 99 as 1900 + year.
      const day = new Date(0);
      day.setUTCFullYear(y, mo - 1, d);
      return (
        day.getUTCFullYear() === y && day.getUTCMonth() === mo - 1 && day.getUTCDate() === d &&
        h < 24 && mi < 60 && s < 60 && oh < 24 && om < 60
      );
    })();
  return ok ? null : problem(422, `${label}: usá fecha, hora y zona (por ejemplo 2026-12-01T00:00:00-03:00)`, "invalid", key);
}
const EMAIL = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;
const badEmail = (email: unknown) => typeof email === "string" && email.trim() !== "" && !EMAIL.test(email.trim());
const cleanOptional = (v: string | null | undefined) => v?.trim() || null;

const UNIT_ENUMS = {
  kind: new Set(["lote", "casa", "departamento", "duplex", "monoambiente", "local", "oficina", "deposito"]),
  status: new Set(["disponible", "reservado", "vendido"]),
  operation: new Set(["venta", "alquiler"]),
};

const validChannel = new Set(["whatsapp", "instagram", "facebook", "web", "referido", "otro"]);
const validOperation = new Set(["compra", "alquiler"]);

/** Reads what the text says and nothing more: what it does not say stays null and goes to `missing`. */
function proposeLead(ctx: Ctx, text: string): LeadProposal {
  const org = ctx.org.id;
  const folded = fold(text);
  const missing: LeadProposal["missing"] = [];

  const phoneMatch = text.match(/\+?\d[\d\s().-]{5,}\d/g)?.find((m) => digitCount(m) >= 6 && digitCount(m) <= 15) ?? null;
  const email = text.match(/[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+/)?.[0] ?? null;
  const name = text.match(/(?:[Mm]e llamo|[Mm]i nombre es|[Ss]oy|[Nn]ombre:?)\s+(\p{Lu}\p{L}+(?:\s+\p{Lu}\p{L}+)?)/u)?.[1] ?? null;
  const phone = phoneMatch?.trim() ?? null;
  if (!name) missing.push("client.name");
  if (!phone) missing.push("client.phone");

  const country = ctx.org.phone_country;
  const existing = phone ? db().clients.find((c) => c.org_id === org && normalizePhone(c.phone, country) === normalizePhone(phone, country)) : undefined;

  const channel = (["instagram", "facebook", "whatsapp", "referido"] as const).find((c) => folded.includes(c)) ?? (/\b(web|formulario|pagina)\b/.test(folded) ? "web" : null);
  const operation = /alquil/.test(folded) ? "alquiler" : /compr|venta|financi|lote|terreno/.test(folded) ? "compra" : null;
  if (!channel) missing.push("lead.channel");
  if (!operation) missing.push("lead.operation");

  const unit = db().units.find((u) => u.org_id === org && fold(u.title).length >= 4 && folded.includes(fold(u.title)));
  const dev = unit ? db().developments.find((d) => d.id === unit.development_id) : db().developments.find((d) => d.org_id === org && fold(d.name).length >= 4 && folded.includes(fold(d.name)));
  if (!unit && !dev) missing.push("lead.property");

  const typeKey = /visit|recorrid|conocer el/.test(folded) ? "visita" : /llam|telefon/.test(folded) ? "llamada" : "nota";
  const types = db().interaction_types.filter((t) => t.org_id === org && t.fields === "none");
  const type = types.find((t) => t.key === typeKey) ?? types[0];
  const body = [...text.replace(/\s+/g, " ")].slice(0, 600).join("");

  return {
    client: { name, phone, email },
    existing_client: existing ? toClientSummary(existing) : null,
    lead: { channel, operation, unit_id: unit?.id ?? null, development_id: unit?.development_id ?? dev?.id ?? null },
    interaction: { type_id: type.id, body },
    missing,
  };
}

// ───────── handlers ─────────

export const handlers = [
  http.get(`${API}/public/organizations/:slug/branding`, async ({ params }) => {
    await latency();
    const org = db().organizations.find((o) => o.slug === params.slug);
    return org ? HttpResponse.json({ slug: org.slug, branding: org.branding }) : notFound();
  }),

  http.get(
    `${API}/me`,
    authed(({ ctx }) => HttpResponse.json(toMe(ctx))),
  ),

  // The user edits their own name and photo (the photo is uploaded first: lib/avatars.ts).
  http.patch(
    `${API}/me`,
    authed(async ({ request, ctx }) => {
      const body = (await request.json()) as MePatch;
      if (notText(body, ["name", "avatar_path"])) return INVALID_BODY();
      if (body.name === null || (typeof body.name === "string" && !body.name.trim())) return problem(422, "Completá el nombre", "invalid", "name");
      const bad = badText({ name: body.name, avatar_path: body.avatar_path });
      if (bad) return bad;
      const path = blankToNull(body.avatar_path);
      if (path) {
        if (path !== avatarPath(ctx.org.id, ctx.user.id)) return problem(422, "Foto inválida", "invalid", "avatar_path");
        if (!db().avatars?.[path]) return problem(422, "Subí la foto antes de guardarla", "invalid", "avatar_path");
      }
      if (typeof body.name === "string") ctx.user.name = body.name.trim();
      if (body.avatar_path !== undefined) ctx.user.avatar_path = path;
      save();
      return HttpResponse.json(toMe(ctx));
    }),
  ),

  http.get(
    `${API}/stages`,
    authed(({ ctx }) =>
      HttpResponse.json(
        db()
          .stages.filter((s) => s.org_id === ctx.org.id)
          .sort((a, b) => a.position - b.position)
          .map(({ org_id: _org, ...s }) => s),
      ),
    ),
  ),

  // Members who left (active: false) are not offered to assign; their old leads keep showing them.
  http.get(`${API}/agents`, authed(({ ctx }) => HttpResponse.json(db().users.filter((u) => u.org_id === ctx.org.id && u.active !== false).map(toAgent)))),

  // ── module: ai_assistant (a rule-based stand-in for the Claude call: it proposes, never saves)
  http.post(
    `${API}/ai/lead-proposals`,
    authed(async ({ request, ctx }) => {
      if (!hasModule(ctx.org.id, "ai_assistant")) return notFound();
      const body = (await request.json()) as LeadProposalInput;
      if (typeof body?.text !== "string" || !["pegado", "dictado"].includes(body.source)) return INVALID_BODY();
      const text = body.text.trim();
      if (!text) return problem(422, "Pegá o dictá la conversación primero", "invalid", "text");
      if (unstorableText(text)) return problem(422, "Texto: tiene un carácter inválido", "invalid", "text");
      if ([...text].length > 20000) return problem(422, "Texto: hasta 20000 caracteres", "invalid", "text");
      await latency();
      return HttpResponse.json(proposeLead(ctx, text));
    }),
  ),

  // ── importing leads from a spreadsheet (lead-import.ts has the rules)
  http.post(
    `${API}/imports/leads`,
    authed(async ({ request, ctx }) => {
      const body = (await request.json()) as { dry_run?: unknown; rows?: unknown };
      // Like the API, a malformed body is 422 before the role is looked at (FastAPI validates first).
      const keysOk = body && typeof body === "object" && Object.keys(body).every((k) => k === "dry_run" || k === "rows");
      if (!keysOk || typeof body.dry_run !== "boolean" || !Array.isArray(body.rows) || body.rows.length < 1 || body.rows.length > 1000 || body.rows.some(badRow)) {
        return INVALID_BODY();
      }
      if (ctx.user.role !== "admin") return problem(403, "Solo un admin puede importar", "forbidden");
      const dryRun = body.dry_run;
      const checked = (body.rows as ImportRow[]).map((raw, i) => ({ sheetRow: raw.row ?? i + 1, ...checkRow(raw) }));
      // A dry run works on a copy of the data, so a repeated phone still finds the client of its first row.
      const store = dryRun ? structuredClone(db()) : db();
      const done = importRows(store, ctx.org, ctx.user, checked.flatMap((c, index) => (c.clean ? [{ index, clean: c.clean }] : [])));
      if (!dryRun) save();
      const rows: ImportRowResult[] = checked.map((c, index) => {
        const r = done.get(index);
        if (!r) return { row: c.sheetRow, status: "error", messages: c.problems, client_id: null, lead_id: null };
        return { ...r, row: c.sheetRow, client_id: dryRun ? null : r.client_id, lead_id: dryRun ? null : r.lead_id };
      });
      const count = (s: ImportRowResult["status"]) => rows.filter((r) => r.status === s).length;
      await latency();
      return HttpResponse.json({
        dry_run: dryRun,
        summary: { total: rows.length, created: count("created"), client_existed: count("client_existed"), skipped: count("skipped"), errors: count("error") },
        rows,
      });
    }),
  ),

  // ── clients
  http.get(
    `${API}/clients`,
    authed(({ request, ctx }) => {
      const url = new URL(request.url);
      const q = url.searchParams.get("q")?.trim();
      const phone = url.searchParams.get("phone");
      const bad = badText({ q, phone });
      if (bad) return bad;
      let rows = db().clients.filter((c) => c.org_id === ctx.org.id);
      // Present without digits (blank or "?phone=") matches nothing, like the API.
      const country = ctx.org.phone_country;
      if (phone !== null) rows = rows.filter((c) => digitCount(phone) > 0 && normalizePhone(c.phone, country) === normalizePhone(phone, country));
      if (q) rows = rows.filter((c) => includes(c.name, q) || includes(c.email, q) || normalizePhone(c.phone, country).includes(phoneFragment(q) || "~"));
      return HttpResponse.json(rows.map(toClientSummary).sort((a, b) => (b.last_activity_at ?? "").localeCompare(a.last_activity_at ?? "")));
    }),
  ),

  http.post(
    `${API}/clients`,
    authed(async ({ request, ctx }) => {
      const body = (await request.json()) as ClientInput;
      if (notText(body, CLIENT_TEXT)) return INVALID_BODY();
      const bad = badText({ name: body.name, phone: body.phone, email: body.email, notes: body.notes });
      if (bad) return bad;
      if (badEmail(body.email)) return problem(422, "Revisá el email", "invalid", "email");
      if (!body.name?.trim() || digitCount(body.phone ?? "") < 6) return problem(422, "Completá nombre y un teléfono válido", "invalid");
      const country = ctx.org.phone_country;
      const dup = db().clients.find((c) => c.org_id === ctx.org.id && normalizePhone(c.phone, country) === normalizePhone(body.phone, country));
      if (dup) return problem(409, `Ya existe un cliente con ese teléfono: ${dup.name}`, "duplicate_phone", dup.id);
      const row: ClientRecord = { id: newId("cli"), org_id: ctx.org.id, name: body.name.trim(), phone: body.phone.trim(), email: cleanOptional(body.email), notes: cleanOptional(body.notes), created_at: nowIso() };
      db().clients.push(row);
      save();
      return HttpResponse.json(toClient(row), { status: 201 });
    }),
  ),

  http.get(
    `${API}/clients/:id`,
    authed(({ params, ctx }) => {
      const c = db().clients.find((x) => x.id === params.id && x.org_id === ctx.org.id);
      if (!c) return notFound();
      const leads = db().leads.filter((l) => l.client_id === c.id && l.org_id === ctx.org.id).sort((a, b) => b.updated_at.localeCompare(a.updated_at));
      return HttpResponse.json({ ...toClient(c), leads: leads.map(toLead) });
    }),
  ),

  http.patch(
    `${API}/clients/:id`,
    authed(async ({ request, params, ctx }) => {
      const c = db().clients.find((x) => x.id === params.id && x.org_id === ctx.org.id);
      if (!c) return notFound();
      const body = (await request.json()) as ClientPatch;
      if (notText(body, CLIENT_TEXT)) return INVALID_BODY();
      // Name and phone can change but not be removed (same messages as the API).
      if (body.name === null) return problem(422, "Completá el nombre", "invalid", "name");
      if (body.phone === null) return problem(422, "Cargá un teléfono con característica (al menos 6 dígitos)", "invalid", "phone");
      const bad = badText({ name: body.name, phone: body.phone, email: body.email, notes: body.notes });
      if (bad) return bad;
      if (badEmail(body.email)) return problem(422, "Revisá el email", "invalid", "email");
      if (body.email !== undefined) body.email = cleanOptional(body.email);
      if (body.notes !== undefined) body.notes = cleanOptional(body.notes);
      if (body.phone !== undefined) {
        if (digitCount(body.phone) < 6) return problem(422, "El teléfono no es válido", "invalid");
        const country = ctx.org.phone_country;
        const dup = db().clients.find((x) => x.org_id === ctx.org.id && x.id !== c.id && normalizePhone(x.phone, country) === normalizePhone(body.phone!, country));
        if (dup) return problem(409, `Ya existe un cliente con ese teléfono: ${dup.name}`, "duplicate_phone", dup.id);
      }
      if (body.name !== undefined && !body.name.trim()) return problem(422, "El nombre no puede quedar vacío", "invalid");
      Object.assign(c, body);
      save();
      return HttpResponse.json(toClient(c));
    }),
  ),

  // ── leads
  http.get(
    `${API}/leads`,
    authed(({ request, ctx }) => {
      const p = new URL(request.url).searchParams;
      let rows = db().leads.filter((l) => l.org_id === ctx.org.id);
      const stage = p.get("stage_id");
      const agent = p.get("agent_id");
      const channel = p.get("channel");
      const dev = p.get("development_id");
      const unit = p.get("unit_id");
      const q = p.get("q")?.trim();
      const bad = badText({ q });
      if (bad) return bad;
      // The period, like the API: a moment with its zone, from inclusive, to exclusive.
      const since = p.get("created_from");
      const until = p.get("created_to");
      const badSince = badMoment(since, "created_from", "Desde");
      if (badSince) return badSince;
      const badUntil = badMoment(until, "created_to", "Hasta");
      if (badUntil) return badUntil;
      if (since !== null && until !== null && Date.parse(since) > Date.parse(until)) {
        return problem(422, "El período termina antes de empezar", "invalid", "created_to");
      }
      // A filter present but empty ("?stage_id=") matches nothing, as in the API (it is not an id);
      // only an absent filter means "all". A channel outside the contract is 422, as in the API.
      if (channel !== null && !validChannel.has(channel)) return INVALID_BODY();
      if (stage !== null) rows = rows.filter((l) => l.stage_id === stage);
      if (agent !== null) rows = rows.filter((l) => (agent === "none" ? l.assigned_agent_id === null : l.assigned_agent_id === agent));
      if (channel !== null) rows = rows.filter((l) => l.channel === channel);
      if (unit !== null) rows = rows.filter((l) => l.unit_id === unit);
      if (since !== null) rows = rows.filter((l) => Date.parse(l.created_at) >= Date.parse(since));
      if (until !== null) rows = rows.filter((l) => Date.parse(l.created_at) < Date.parse(until));
      if (dev !== null) {
        const unitsOfDev = new Set(db().units.filter((u) => u.org_id === ctx.org.id && u.development_id === dev).map((u) => u.id));
        rows = rows.filter((l) => l.development_id === dev || (l.unit_id !== null && unitsOfDev.has(l.unit_id)));
      }
      const leads = rows.map(toLead);
      const filtered = q ? leads.filter((l) => includes(l.client.name, q) || normalizePhone(l.client.phone, ctx.org.phone_country).includes(phoneFragment(q) || "~")) : leads;
      return HttpResponse.json(filtered.sort((a, b) => b.updated_at.localeCompare(a.updated_at)));
    }),
  ),

  http.post(
    `${API}/leads`,
    authed(async ({ request, ctx }) => {
      const raw = (await request.json()) as LeadInput;
      if (notText(raw, [...LEAD_IDS, "note"])) return INVALID_BODY();
      const body: LeadInput = { ...raw, unit_id: blankToNull(raw.unit_id), development_id: blankToNull(raw.development_id), stage_id: blankToNull(raw.stage_id), assigned_agent_id: blankToNull(raw.assigned_agent_id) };
      const org = ctx.org.id;
      if (!db().clients.some((c) => c.id === body.client_id && c.org_id === org)) return notFound();
      if (!validChannel.has(body.channel) || !validOperation.has(body.operation)) return problem(422, "Canal u operación inválidos", "invalid");
      if (body.unit_id && !db().units.some((u) => u.id === body.unit_id && u.org_id === org)) return notFound();
      if (body.development_id && !db().developments.some((d) => d.id === body.development_id && d.org_id === org)) return notFound();
      // Both given: the unit must be one of the development's (contract).
      if (body.unit_id && body.development_id && db().units.find((u) => u.id === body.unit_id)?.development_id !== body.development_id) {
        return problem(422, "La unidad no es de ese desarrollo", "invalid");
      }
      const badNote = badText({ note: body.note });
      if (badNote) return badNote;
      const stages = db().stages.filter((s) => s.org_id === org).sort((a, b) => a.position - b.position);
      const stage_id = body.stage_id ?? stages[0].id;
      if (!stages.some((s) => s.id === stage_id)) return problem(422, "Etapa inválida", "invalid");
      let assigned = body.assigned_agent_id ?? null;
      if (ctx.user.role === "agent") assigned = ctx.user.id;
      else if (assigned && !isAssignable(org, assigned)) return problem(422, "Asesor inválido", "invalid");
      const now = nowIso();
      const row: LeadRecord = { id: newId("lead"), org_id: org, client_id: body.client_id, unit_id: body.unit_id ?? null, development_id: body.development_id ?? null, channel: body.channel, operation: body.operation, stage_id, assigned_agent_id: assigned, created_via: body.created_via ?? "formulario", created_at: now, updated_at: now, last_interaction_at: null };
      db().leads.push(row);
      const note = body.note?.trim();
      if (note) logInteraction(row, "nota", { body: note, details: {}, author_id: ctx.user.id, occurred_at: now });
      save();
      return HttpResponse.json(toLead(row), { status: 201 });
    }),
  ),

  http.get(
    `${API}/leads/:id`,
    authed(({ params, ctx }) => {
      const l = db().leads.find((x) => x.id === params.id && x.org_id === ctx.org.id);
      return l ? HttpResponse.json(toLead(l)) : notFound();
    }),
  ),

  http.patch(
    `${API}/leads/:id`,
    authed(async ({ request, params, ctx }) => {
      const org = ctx.org.id;
      const l = db().leads.find((x) => x.id === params.id && x.org_id === org);
      if (!l) return notFound();
      const raw = (await request.json()) as LeadPatch;
      if (notText(raw, LEAD_IDS)) return INVALID_BODY();
      // Like the API, the text is checked before the permissions (FastAPI validates the body first).
      const badReason = badText({ lost_reason: raw.lost_reason });
      if (badReason) return badReason;
      const body: LeadPatch = {
        ...raw,
        unit_id: blankToNull(raw.unit_id),
        development_id: blankToNull(raw.development_id),
        assigned_agent_id: blankToNull(raw.assigned_agent_id),
        lost_reason: blankToNull(raw.lost_reason),
      };
      for (const key of ["unit_id", "development_id", "assigned_agent_id", "lost_reason"] as const) if (body[key] === undefined) delete body[key];
      const isAdmin = ctx.user.role === "admin";
      if (!isAdmin && l.assigned_agent_id !== ctx.user.id) return problem(403, "Solo podés editar los leads que tenés asignados", "forbidden");
      if (body.assigned_agent_id !== undefined && body.assigned_agent_id !== l.assigned_agent_id) {
        if (!isAdmin) return problem(403, "Solo un admin puede reasignar leads", "forbidden");
        if (body.assigned_agent_id && !isAssignable(org, body.assigned_agent_id)) return problem(422, "Asesor inválido", "invalid");
      }
      if (body.stage_id === null || ("stage_id" in body && !body.stage_id?.trim())) return problem(422, "Elegí una etapa", "invalid");
      if (body.channel === null || body.operation === null) return problem(422, "Elegí el canal y la operación", "invalid");
      if (body.stage_id && !db().stages.some((s) => s.id === body.stage_id && s.org_id === org)) return problem(422, "Etapa inválida", "invalid");
      if (body.channel && !validChannel.has(body.channel)) return problem(422, "Canal inválido", "invalid");
      if (body.operation && !validOperation.has(body.operation)) return problem(422, "Operación inválida", "invalid");
      if (body.unit_id && !db().units.some((u) => u.id === body.unit_id && u.org_id === org)) return notFound();
      if (body.development_id && !db().developments.some((d) => d.id === body.development_id && d.org_id === org)) return notFound();
      // The property: the values the lead ends up with. A unit alone replaces the development (as in the new-lead form).
      const patch: LeadPatch = { ...body };
      if (patch.unit_id && patch.development_id === undefined) patch.development_id = null;
      const unitId = patch.unit_id !== undefined ? patch.unit_id : l.unit_id;
      const devId = patch.development_id !== undefined ? patch.development_id : l.development_id;
      if (unitId && devId && db().units.find((u) => u.id === unitId)?.development_id !== devId) return problem(422, "La unidad no es de ese desarrollo", "invalid");
      // The lost reason: only for a lead that ends up in a `lost` stage; leaving it clears the reason.
      const lost = db().stages.find((s) => s.id === (patch.stage_id ?? l.stage_id))?.kind === "lost";
      if (patch.lost_reason && !lost) return problem(422, "El motivo es solo para leads perdidos", "invalid");
      if (!lost) patch.lost_reason = null;
      const from = l.stage_id;
      const fromAgent = l.assigned_agent_id;
      Object.assign(l, patch, { updated_at: nowIso() });
      if (body.stage_id && body.stage_id !== from)
        logInteraction(l, "cambio_etapa", { body: null, details: { from_stage_id: from, to_stage_id: body.stage_id, ...(l.lost_reason ? { lost_reason: l.lost_reason } : {}) }, author_id: ctx.user.id, occurred_at: l.updated_at });
      if (body.assigned_agent_id !== undefined && body.assigned_agent_id !== fromAgent)
        logInteraction(l, "reasignacion", { body: null, details: { from_agent: agentRef(fromAgent), to_agent: agentRef(body.assigned_agent_id) }, author_id: ctx.user.id, occurred_at: l.updated_at });
      save();
      return HttpResponse.json(toLead(l));
    }),
  ),

  // ── interactions
  http.get(
    `${API}/interaction-types`,
    authed(({ ctx }) =>
      HttpResponse.json(db().interaction_types.filter((t) => t.org_id === ctx.org.id).sort((a, b) => a.position - b.position).map(toInteractionType)),
    ),
  ),

  http.get(
    `${API}/leads/:id/interactions`,
    authed(({ params, ctx }) => {
      const l = db().leads.find((x) => x.id === params.id && x.org_id === ctx.org.id);
      if (!l) return notFound();
      return HttpResponse.json(db().interactions.filter((i) => i.lead_id === l.id).sort(newestFirst).map((i) => toInteraction(i)));
    }),
  ),

  http.post(
    `${API}/leads/:id/interactions`,
    authed(async ({ request, params, ctx }) => {
      const l = db().leads.find((x) => x.id === params.id && x.org_id === ctx.org.id);
      if (!l) return notFound();
      if (ctx.user.role !== "admin" && l.assigned_agent_id !== ctx.user.id) return problem(403, "Solo podés registrar interacciones en los leads que tenés asignados", "forbidden");
      const body = (await request.json()) as InteractionInput;
      if (notText(body, ["type_id", "body", "occurred_at"])) return INVALID_BODY();
      const badBody = badText({ body: body.body });
      if (badBody) return badBody;
      const badDetails = detailsProblem(body.details);
      if (badDetails) return problem(422, badDetails, "invalid");
      const type = db().interaction_types.find((t) => t.id === body.type_id && t.org_id === ctx.org.id);
      if (!type || type.system) return problem(422, "Tipo de interacción inválido", "invalid");
      const text = body.body?.trim() || null;
      if (type.fields === "none" && !text) return problem(422, "Escribí qué pasó", "invalid");
      const details = cleanDetails(type, body.details);
      if (typeof details === "string") return problem(422, details, "invalid");
      const occurred_at = body.occurred_at ?? nowIso();
      if (Number.isNaN(Date.parse(occurred_at)) || Date.parse(occurred_at) > Date.now() + 60_000) return problem(422, "La fecha no puede ser futura", "invalid");
      const row = logInteraction(l, type.key, { body: text, details, author_id: ctx.user.id, occurred_at: new Date(occurred_at).toISOString() });
      l.updated_at = nowIso();
      save();
      return HttpResponse.json(toInteraction(row), { status: 201 });
    }),
  ),

  http.get(
    `${API}/clients/:id/interactions`,
    authed(({ params, ctx }) => {
      const c = db().clients.find((x) => x.id === params.id && x.org_id === ctx.org.id);
      if (!c) return notFound();
      const leadIds = new Set(db().leads.filter((l) => l.client_id === c.id && l.org_id === ctx.org.id).map((l) => l.id));
      return HttpResponse.json(db().interactions.filter((i) => leadIds.has(i.lead_id)).sort(newestFirst).map((i) => toInteraction(i, true)));
    }),
  ),

  // ── catalog
  http.get(
    `${API}/developments`,
    authed(({ request, ctx }) => {
      const p = new URL(request.url).searchParams;
      const q = p.get("q")?.trim();
      const city = p.get("city")?.trim();
      const bad = badText({ q, city });
      if (bad) return bad;
      let rows = db().developments.filter((d) => d.org_id === ctx.org.id);
      if (q) rows = rows.filter((d) => includes(d.name, q) || includes(d.city, q));
      if (city) rows = rows.filter((d) => d.city === city);
      return HttpResponse.json(rows.map((d) => toDevelopment(ctx.org.id, d)).sort((a, b) => a.name.localeCompare(b.name, "es")));
    }),
  ),

  http.get(
    `${API}/developments/:id`,
    authed(({ params, ctx }) => {
      const d = db().developments.find((x) => x.id === params.id && x.org_id === ctx.org.id);
      if (!d) return notFound();
      const closed = new Set(db().stages.filter((s) => s.org_id === ctx.org.id && s.kind !== "open").map((s) => s.id));
      const unitIds = new Set(db().units.filter((u) => u.development_id === d.id).map((u) => u.id));
      const open = db().leads.filter((l) => l.org_id === ctx.org.id && !closed.has(l.stage_id) && (l.development_id === d.id || (l.unit_id && unitIds.has(l.unit_id)))).length;
      return HttpResponse.json({ ...toDevelopment(ctx.org.id, d), description: d.description, financing: d.financing, open_lead_count: open });
    }),
  ),

  http.get(
    `${API}/units`,
    authed(({ request, ctx }) => {
      const p = new URL(request.url).searchParams;
      let rows = db().units.filter((u) => u.org_id === ctx.org.id);
      const dev = p.get("development_id");
      // Present but empty matches nothing, as in the API; absent means all.
      if (dev !== null) rows = rows.filter((u) => (dev === "none" ? u.development_id === null : u.development_id === dev));
      for (const key of ["kind", "status", "operation"] as const) {
        const v = p.get(key);
        if (v !== null && !UNIT_ENUMS[key].has(v)) return INVALID_BODY(); // outside the contract's enum: 422, as in the API
        if (v) rows = rows.filter((u) => u[key] === v);
      }
      const q = p.get("q")?.trim();
      const bad = badText({ q });
      if (bad) return bad;
      if (q) rows = rows.filter((u) => includes(u.title, q) || includes(u.code, q) || includes(u.city, q));
      return HttpResponse.json(rows.map(toUnit));
    }),
  ),

  http.get(
    `${API}/units/:id`,
    authed(({ params, ctx }) => {
      const u = db().units.find((x) => x.id === params.id && x.org_id === ctx.org.id);
      return u ? HttpResponse.json(toUnit(u)) : notFound();
    }),
  ),

  // ── module: reports (daily summary, daily email settings; admin only)
  http.get(
    `${API}/reports/daily-summary`,
    authed(({ request, ctx }) => {
      const denied = reportsGate(ctx);
      if (denied) return denied;
      const config = dailyEmailOf(ctx.org);
      const raw = new URL(request.url).searchParams.get("date");
      const today = todayIn(config.timezone);
      if (raw !== null && (!/^\d{4}-\d{2}-\d{2}$/.test(raw) || Number.isNaN(Date.parse(`${raw}T00:00:00Z`)) || new Date(`${raw}T00:00:00Z`).toISOString().slice(0, 10) !== raw || raw > today)) {
        return INVALID_BODY();
      }
      return HttpResponse.json(dailySummary(db(), ctx.org, config, raw ?? today));
    }),
  ),

  http.get(
    `${API}/modules/reports/daily-email`,
    authed(({ ctx }) => reportsGate(ctx) ?? HttpResponse.json(dailyEmailOf(ctx.org))),
  ),

  http.put(
    `${API}/modules/reports/daily-email`,
    authed(async ({ request, ctx }) => {
      const denied = reportsGate(ctx);
      if (denied) return denied;
      const body = (await request.json().catch(() => null)) as Record<string, unknown> | null;
      const config = cleanDailyEmail(ctx.org.id, body);
      if (typeof config === "string") return problem(422, config, "invalid");
      ctx.org.settings = { ...ctx.org.settings, reports: { ...ctx.org.settings?.reports, daily_email: config } };
      save();
      return HttpResponse.json(config);
    }),
  ),

  http.post(
    `${API}/modules/reports/daily-email/test`,
    authed(({ ctx }) => reportsGate(ctx) ?? HttpResponse.json({ sent_to: ctx.user.email }, { status: 202 })),
  ),

  // ── module: aguavista (Solari only)
  http.get(
    `${API}/modules/aguavista/lots`,
    authed(({ ctx }) => {
      if (!hasModule(ctx.org.id, "aguavista")) return notFound();
      return HttpResponse.json(db().aguavista_lots.filter((l) => l.org_id === ctx.org.id).map(toLot).filter(Boolean));
    }),
  ),

  http.patch(
    `${API}/modules/aguavista/lots/:id`,
    authed(async ({ request, params, ctx }) => {
      if (!hasModule(ctx.org.id, "aguavista")) return notFound();
      const lot = db().aguavista_lots.find((l) => l.unit_id === params.id && l.org_id === ctx.org.id);
      const unit = lot && db().units.find((u) => u.id === lot.unit_id && u.org_id === ctx.org.id);
      if (!lot || !unit) return notFound();
      const { status } = (await request.json()) as { status: string };
      if (!["disponible", "reservado", "vendido"].includes(status)) return problem(422, "Estado inválido", "invalid");
      if (unit.status !== status) {
        const changes = (db().unit_status_changes ??= []);
        changes.push({ org_id: ctx.org.id, unit_id: unit.id, from_status: unit.status, to_status: status as UnitRecord["status"], changed_by: ctx.user.id, changed_at: nowIso() });
      }
      unit.status = status as UnitRecord["status"];
      save();
      return HttpResponse.json(toLot(lot));
    }),
  ),

  http.get(
    `${API}/modules/aguavista/plan`,
    authed(({ ctx }) => {
      const m = db().organization_modules.find((x) => x.org_id === ctx.org.id && x.key === "aguavista" && x.enabled);
      return m ? HttpResponse.json(m.config) : notFound();
    }),
  ),
];
