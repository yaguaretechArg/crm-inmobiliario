import { isStale } from "@/components/domain/leads";
import type { Lead, Stage } from "@/lib/api/types";
import { daysSince, STALE_DAYS } from "@/lib/format";

export type PeriodKey = "todo" | "hoy" | "7d" | "mes" | "rango";

export const PERIOD_LABEL: Record<PeriodKey, string> = { todo: "Todo", hoy: "Hoy", "7d": "Últimos 7 días", mes: "Este mes", rango: "Elegir fechas" };

export const STALE_DAY_OPTIONS = [3, 7, 14, 30] as const;

const pad = (n: number, w = 2) => String(n).padStart(w, "0");

/** A moment as ISO 8601 with the browser's zone offset (e.g. 2026-12-01T00:00:00-03:00), as the API asks. */
export function toZonedIso(d: Date): string {
  const off = -d.getTimezoneOffset();
  const sign = off >= 0 ? "+" : "-";
  const abs = Math.abs(off);
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}${sign}${pad(Math.floor(abs / 60))}:${pad(abs % 60)}`;
}

/** Parses `YYYY-MM-DD` as a local day (not UTC). */
function localDay(ymd: string): Date | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(ymd);
  if (!m) return null;
  const d = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
  return Number.isNaN(d.getTime()) ? null : d;
}

/**
 * created_from (inclusive) and created_to (exclusive) for a period, with day limits in the
 * browser's zone. "rango" takes whole days from `from` to `to` (both included).
 */
export function periodRange(key: PeriodKey, now: Date, custom?: { from?: string; to?: string }): { created_from?: string; created_to?: string } {
  const startOfDay = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate());
  const addDays = (d: Date, n: number) => new Date(d.getFullYear(), d.getMonth(), d.getDate() + n);
  const out: { created_from?: string; created_to?: string } = {};
  if (key === "hoy") {
    out.created_from = toZonedIso(startOfDay(now));
    out.created_to = toZonedIso(addDays(startOfDay(now), 1));
  } else if (key === "7d") {
    out.created_from = toZonedIso(addDays(startOfDay(now), -6));
    out.created_to = toZonedIso(addDays(startOfDay(now), 1));
  } else if (key === "mes") {
    out.created_from = toZonedIso(new Date(now.getFullYear(), now.getMonth(), 1));
    out.created_to = toZonedIso(new Date(now.getFullYear(), now.getMonth() + 1, 1));
  } else if (key === "rango") {
    const from = custom?.from ? localDay(custom.from) : null;
    const to = custom?.to ? localDay(custom.to) : null;
    if (from) out.created_from = toZonedIso(from);
    if (to) out.created_to = toZonedIso(addDays(to, 1));
  }
  return out;
}

export type Count = { key: string; label: string; count: number };

/** Counts leads per stage, in the pipeline's order (stages with no leads included). */
export function countByStage(leads: Lead[], stages: Stage[]): Array<Count & { stage: Stage }> {
  const n = new Map<string, number>();
  for (const l of leads) n.set(l.stage_id, (n.get(l.stage_id) ?? 0) + 1);
  return [...stages].sort((a, b) => a.position - b.position).map((s) => ({ key: s.id, label: s.name, count: n.get(s.id) ?? 0, stage: s }));
}

/** Counts per advisor, most leads first; leads with no advisor go in their own row. */
export function countByAgent(leads: Lead[]): Count[] {
  const rows = new Map<string, Count>();
  for (const l of leads) {
    const key = l.assigned_agent?.id ?? "none";
    const row = rows.get(key) ?? { key, label: l.assigned_agent?.name ?? "Sin asignar", count: 0 };
    row.count += 1;
    rows.set(key, row);
  }
  return [...rows.values()].sort((a, b) => b.count - a.count || a.label.localeCompare(b.label, "es"));
}

/** Counts per channel, most leads first (channels with none are left out). */
export function countByChannel(leads: Lead[], label: Record<string, string>): Count[] {
  const rows = new Map<string, Count>();
  for (const l of leads) {
    const row = rows.get(l.channel) ?? { key: l.channel, label: label[l.channel] ?? l.channel, count: 0 };
    row.count += 1;
    rows.set(l.channel, row);
  }
  return [...rows.values()].sort((a, b) => b.count - a.count || a.label.localeCompare(b.label, "es"));
}

/** Open leads with no contact for `days` or more, the longest-waiting first. */
export function staleLeads(leads: Lead[], stageById: Map<string, Stage>, days = STALE_DAYS, now = Date.now()): Lead[] {
  const waited = (l: Lead) => daysSince(l.last_interaction_at ?? l.created_at, now) ?? 0;
  return leads.filter((l) => isStale(l, stageById.get(l.stage_id), now, days)).sort((a, b) => waited(b) - waited(a));
}
