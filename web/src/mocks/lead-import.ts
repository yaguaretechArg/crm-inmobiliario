import { newId, normalizePhone, nowIso } from "./db";
import type { ClientRecord, InteractionRecord, LeadRecord, OrgRecord, UserRecord } from "./seed";
import type { MockDb } from "./seed";

/**
 * POST /imports/leads in the demo: the same checks, messages and results as the API
 * (api/src/crm_api/lead_import.py for each value, the database function app.import_leads for what it
 * resolves and writes). A dry run works on a copy of the data and throws it away.
 */

type Cell = string | number | boolean | null | undefined;
export type ImportRow = { row?: number } & Record<string, Cell>;
export type ImportRowResult = { row: number; status: "created" | "client_existed" | "skipped" | "error"; messages: string[]; client_id: string | null; lead_id: string | null };

const KEYS = ["name", "phone", "email", "client_notes", "operation", "channel", "stage", "lost_reason", "agent_email", "unit_code", "development", "created_on", "note", "note_on"];
const CHANNELS = ["whatsapp", "instagram", "facebook", "web", "referido", "otro"];
const OPERATIONS = ["compra", "alquiler"];
const EMAIL = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;
const DAY = /^(\d{1,2})\/(\d{1,2})\/(\d{4})$/;
// Paraguay, Argentina and Brazil (the countries the API knows) are all at UTC−3 all year: noon there is 15:00 UTC.
const OFFSET_HOURS = 3;

const unstorable = (t: string) => {
  if (t.includes("\u0000")) return true;
  try {
    encodeURIComponent(t);
    return false;
  } catch {
    return true;
  }
};
// Characters as the API counts them (code points: an emoji is 1).
const length = (t: string) => [...t].length;

function text(v: Cell, label: string, max: number, problems: string[], required = false): string | null {
  if (v === null || v === undefined || (typeof v === "string" && !v.trim())) {
    if (required) problems.push(`${label}: falta`);
    return null;
  }
  if (typeof v !== "string") {
    problems.push(`${label}: tiene que ser texto`);
    return null;
  }
  const t = v.trim();
  if (unstorable(t)) {
    problems.push(`${label}: tiene un carácter inválido`);
    return null;
  }
  if (length(t) > max) {
    problems.push(`${label}: hasta ${max} caracteres`);
    return null;
  }
  return t;
}

function phone(v: Cell, problems: string[]): string | null {
  if (typeof v === "boolean") {
    problems.push("Teléfono: tiene que ser texto o número");
    return null;
  }
  const p = text(typeof v === "number" && Number.isInteger(v) ? String(v) : v, "Teléfono", 30, problems, true);
  if (p !== null && (p.match(/\d/g) ?? []).length < 6) {
    problems.push("Teléfono: con característica, al menos 6 dígitos");
    return null;
  }
  return p;
}

function email(v: Cell, label: string, problems: string[]): string | null {
  const e = text(v, label, 254, problems);
  if (e !== null && !EMAIL.test(e)) {
    problems.push(`${label}: no es un email`);
    return null;
  }
  return e?.toLowerCase() ?? null;
}

function choice(v: Cell, label: string, allowed: string[], problems: string[]): string | null {
  const t = text(v, label, 50, problems, true);
  if (t === null) return null;
  if (!allowed.includes(t.toLowerCase())) {
    problems.push(`${label}: ${allowed.join(", ")}`);
    return null;
  }
  return t.toLowerCase();
}

const iso = (y: number, m: number, d: number) => {
  const date = new Date(Date.UTC(0, m - 1, d));
  date.setUTCFullYear(y); // not Date.UTC(y, …): it reads a year from 0 to 99 as 1900 + year
  return date.getUTCFullYear() === y && date.getUTCMonth() === m - 1 && date.getUTCDate() === d ? date.toISOString().slice(0, 10) : null;
};

/** A day as YYYY-MM-DD, from dd/mm/aaaa or an Excel date cell (days since 1899-12-30). */
function day(v: Cell, label: string, problems: string[]): string | null {
  if (v === null || v === undefined || (typeof v === "string" && !v.trim())) return null;
  if (typeof v === "boolean") {
    problems.push(`${label}: dd/mm/aaaa`);
    return null;
  }
  if (typeof v === "number") {
    if (!Number.isInteger(v) || v < 61 || v > 2958465) {
      problems.push(`${label}: dd/mm/aaaa`);
      return null;
    }
    return new Date(Date.UTC(1899, 11, 30) + v * 86400000).toISOString().slice(0, 10);
  }
  const m = DAY.exec(v.trim());
  if (!m) {
    problems.push(`${label}: dd/mm/aaaa`);
    return null;
  }
  const out = iso(Number(m[3]), Number(m[2]), Number(m[1]));
  if (out === null) problems.push(`${label}: esa fecha no existe`);
  return out;
}

type Clean = Record<(typeof KEYS)[number], string | null>;

export function checkRow(raw: ImportRow): { clean: Clean | null; problems: string[] } {
  const problems: string[] = [];
  const clean: Clean = {
    name: text(raw.name, "Nombre", 200, problems, true),
    phone: phone(raw.phone, problems),
    email: email(raw.email, "Email", problems),
    client_notes: text(raw.client_notes, "Notas del cliente", 5000, problems),
    operation: choice(raw.operation, "Operación", OPERATIONS, problems),
    channel: choice(raw.channel, "Canal", CHANNELS, problems),
    stage: text(raw.stage, "Etapa", 200, problems),
    lost_reason: text(raw.lost_reason, "Motivo de pérdida", 500, problems),
    agent_email: email(raw.agent_email, "Asesor (email)", problems),
    unit_code: text(raw.unit_code, "Código de unidad", 50, problems),
    development: text(raw.development, "Desarrollo", 200, problems),
    created_on: day(raw.created_on, "Fecha de consulta", problems),
    note: text(raw.note, "Última nota", 5000, problems),
    note_on: day(raw.note_on, "Fecha de la última nota", problems),
  };
  return problems.length ? { clean: null, problems } : { clean, problems: [] };
}

/** An unknown key or a value that is not a cell: the API answers 422 for the whole body. */
export function badRow(raw: unknown): boolean {
  if (typeof raw !== "object" || raw === null || Array.isArray(raw)) return true;
  return Object.entries(raw).some(([k, v]) =>
    k === "row" ? !(Number.isInteger(v) && (v as number) >= 1 && (v as number) <= 1_000_000) : !KEYS.includes(k) || !(v === null || ["string", "number", "boolean"].includes(typeof v)),
  );
}

class RowError extends Error {}

const noonOf = (d: string) => new Date(`${d}T${String(12 + OFFSET_HOURS).padStart(2, "0")}:00:00.000Z`).toISOString();

/** What app.import_leads does, on `store` (the demo's data, or a copy for a dry run). */
export function importRows(store: MockDb, org: OrgRecord, user: UserRecord, rows: Array<{ index: number; clean: Clean }>): Map<number, ImportRowResult> {
  const out = new Map<number, ImportRowResult>();
  const now = nowIso();
  const today = new Date(Date.now() - OFFSET_HOURS * 3600000).toISOString().slice(0, 10);
  const country = org.phone_country;
  const stages = store.stages.filter((s) => s.org_id === org.id).sort((a, b) => a.position - b.position);
  const noteType = store.interaction_types.find((t) => t.org_id === org.id && t.key === "nota");
  const lower = (t: string | null) => (t ?? "").toLowerCase();

  for (const { index, clean: r } of rows) {
    try {
      const stage = r.stage ? stages.find((s) => lower(s.name) === lower(r.stage)) : stages[0];
      if (!stage) throw new RowError(`Etapa «${r.stage}»: no existe en esta inmobiliaria`);
      if (r.lost_reason && stage.kind !== "lost") throw new RowError("El motivo de pérdida va solo con una etapa de pérdida");
      let agent: string | null = null;
      if (r.agent_email) {
        agent = store.users.find((u) => u.org_id === org.id && u.active !== false && lower(u.email) === r.agent_email)?.id ?? null;
        if (!agent) throw new RowError(`Asesor ${r.agent_email}: no es un miembro activo de la inmobiliaria`);
      }
      const unit = r.unit_code ? store.units.find((u) => u.org_id === org.id && lower(u.code) === lower(r.unit_code)) : null;
      if (r.unit_code && !unit) throw new RowError(`Unidad ${r.unit_code}: no está en el catálogo`);
      const dev = r.development ? store.developments.find((d) => d.org_id === org.id && lower(d.name) === lower(r.development)) : null;
      if (r.development && !dev) throw new RowError(`Desarrollo «${r.development}»: no está en el catálogo`);
      if (unit && dev && unit.development_id !== dev.id) throw new RowError(`La unidad ${r.unit_code} no es del desarrollo «${r.development}»`);
      if (r.created_on && r.created_on > today) throw new RowError("Fecha de consulta: no puede ser futura");
      if (r.note_on && r.note_on > today) throw new RowError("Fecha de la última nota: no puede ser futura");
      if (r.note_on && !r.note) throw new RowError("Hay fecha de la última nota pero no la nota");
      if (r.note_on && r.created_on && r.note_on < r.created_on) throw new RowError("Fecha de la última nota: no puede ser anterior a la de la consulta");
      const createdAt = r.created_on && noonOf(r.created_on) < now ? noonOf(r.created_on) : now;
      const noteAt = [r.note_on && noonOf(r.note_on) < now ? noonOf(r.note_on) : now, createdAt].sort().at(-1)!;

      const messages: string[] = [];
      const key = normalizePhone(r.phone!, country);
      let client: ClientRecord | undefined = store.clients.find((c) => c.org_id === org.id && normalizePhone(c.phone, country) === key);
      let status: ImportRowResult["status"] = client ? "client_existed" : "created";
      if (client && lower(client.name) !== lower(r.name)) messages.push(`El cliente ya existía como «${client.name}»: se mantiene ese nombre`);
      if (
        client &&
        store.leads.some(
          (l) =>
            l.org_id === org.id &&
            l.client_id === client!.id &&
            l.operation === r.operation &&
            (unit ? l.unit_id === unit.id : l.unit_id === null && l.development_id === (dev?.id ?? null)),
        )
      ) {
        status = "skipped";
        messages.push("Ya existe esta consulta para este cliente");
      }
      let lead: LeadRecord | null = null;
      if (status !== "skipped") {
        if (!client) {
          client = { id: newId("cli"), org_id: org.id, name: r.name!, phone: r.phone!, email: r.email, notes: r.client_notes, created_at: now };
          store.clients.push(client);
        }
        lead = {
          id: newId("lead"),
          org_id: org.id,
          client_id: client.id,
          unit_id: unit?.id ?? null,
          development_id: dev?.id ?? null, // a unit alone leaves it empty, as POST /leads does
          channel: r.channel as LeadRecord["channel"],
          operation: r.operation as LeadRecord["operation"],
          stage_id: stage.id,
          assigned_agent_id: agent,
          created_via: "import",
          created_at: createdAt,
          updated_at: now,
          last_interaction_at: null,
          lost_reason: stage.kind === "lost" ? r.lost_reason : null,
        };
        store.leads.push(lead);
        if (r.note && noteType) {
          const note: InteractionRecord = { id: newId("int"), org_id: org.id, lead_id: lead.id, type_id: noteType.id, body: r.note, details: {}, author_id: user.id, occurred_at: noteAt, created_at: now };
          store.interactions.push(note);
          lead.last_interaction_at = noteAt;
        }
      }
      out.set(index, { row: index, status, messages, client_id: client?.id ?? null, lead_id: lead?.id ?? null });
    } catch (e) {
      if (!(e instanceof RowError)) throw e;
      out.set(index, { row: index, status: "error", messages: [e.message], client_id: null, lead_id: null });
    }
  }
  return out;
}
