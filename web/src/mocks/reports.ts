import type { Agent, Channel, DailyEmailConfig, DailySummary } from "@/lib/api/types";

import type { MockDb, OrgRecord } from "./seed";

/** Defaults of `organizations.settings -> reports -> daily_email` when nobody configured it. */
export function defaultDailyEmail(org: OrgRecord): DailyEmailConfig {
  return {
    enabled: false,
    send_time: "08:00",
    timezone: org.phone_country === "595" ? "America/Asuncion" : "America/Argentina/Buenos_Aires",
    recipient_ids: [],
    stale_after_days: 3,
  };
}

const CHANNEL_NAMES: Record<Channel, string> = {
  whatsapp: "WhatsApp",
  instagram: "Instagram",
  facebook: "Facebook",
  web: "Web",
  referido: "Referido",
  otro: "Otro",
};

const DAY = 86_400_000;

/** Offset of a zone at an instant, in ms (positive east of UTC). */
function zoneOffset(ts: number, timeZone: string): number {
  const p = Object.fromEntries(
    new Intl.DateTimeFormat("en-US", { timeZone, hourCycle: "h23", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit" })
      .formatToParts(new Date(ts))
      .map((x) => [x.type, x.value]),
  );
  return Date.UTC(+p.year, +p.month - 1, +p.day, +p.hour, +p.minute, +p.second) - Math.floor(ts / 1000) * 1000;
}

/** Today's date (AAAA-MM-DD) in the zone. */
export function todayIn(timeZone: string, now = Date.now()): string {
  return new Date(now + zoneOffset(now, timeZone)).toISOString().slice(0, 10);
}

/** [start, end) of a calendar day in the zone, in ms. */
export function dayRange(date: string, timeZone: string): [number, number] {
  const midnightUtc = Date.parse(`${date}T00:00:00Z`);
  const start = midnightUtc - zoneOffset(midnightUtc - zoneOffset(midnightUtc, timeZone), timeZone);
  const nextUtc = midnightUtc + DAY;
  const end = nextUtc - zoneOffset(nextUtc - zoneOffset(nextUtc, timeZone), timeZone);
  return [start, end];
}

const toAgent = (u: MockDb["users"][number]): Agent => ({ id: u.id, name: u.name, role: u.role, avatar_path: u.avatar_path ?? null });

const bump = (m: Map<string, number>, k: string) => m.set(k, (m.get(k) ?? 0) + 1);
const rows = (m: Map<string, number>, name: (k: string) => string) =>
  [...m].map(([key, count]) => ({ key, name: name(key), count })).sort((a, b) => b.count - a.count || a.name.localeCompare(b.name));

/** The daily summary of one organization: the single calculation the email and the Claude connector share. */
export function dailySummary(data: MockDb, org: OrgRecord, config: DailyEmailConfig, date: string): DailySummary {
  const [start, end] = dayRange(date, config.timezone);
  const inDay = (iso: string) => {
    const t = Date.parse(iso);
    return t >= start && t < end;
  };
  const stages = data.stages.filter((s) => s.org_id === org.id).sort((a, b) => a.position - b.position);
  const stageById = new Map(stages.map((s) => [s.id, s]));
  const agents = data.users.filter((u) => u.org_id === org.id && u.active !== false).sort((a, b) => a.name.localeCompare(b.name));
  const leads = data.leads.filter((l) => l.org_id === org.id);
  const types = new Map(data.interaction_types.filter((t) => t.org_id === org.id).map((t) => [t.id, t]));
  const leadIds = new Set(leads.map((l) => l.id));
  const all = data.interactions.filter((i) => leadIds.has(i.lead_id));
  const real = all.filter((i) => !types.get(i.type_id)?.system);
  const changes = all.filter((i) => types.get(i.type_id)?.key === "cambio_etapa");

  const newLeads = leads.filter((l) => inDay(l.created_at));
  const byChannel = new Map<string, number>();
  for (const l of newLeads) bump(byChannel, l.channel);

  const dayReal = real.filter((i) => inDay(i.occurred_at));
  const byType = new Map<string, number>();
  for (const i of dayReal) bump(byType, types.get(i.type_id)!.key);

  const dayChanges = changes.filter((i) => inDay(i.occurred_at));
  let won = 0;
  let lost = 0;
  const lostReasons = new Map<string, number>();
  for (const c of dayChanges) {
    const kind = stageById.get(String(c.details.to_stage_id))?.kind;
    if (kind === "won") won++;
    if (kind === "lost") {
      lost++;
      bump(lostReasons, typeof c.details.lost_reason === "string" && c.details.lost_reason ? c.details.lost_reason : "sin_motivo");
    }
  }

  // Stage of each lead at the end of the day: undo the changes made after it.
  const stageAtEnd = (leadId: string, current: string) => {
    const later = changes.filter((c) => c.lead_id === leadId && Date.parse(c.occurred_at) >= end).sort((a, b) => a.occurred_at.localeCompare(b.occurred_at))[0];
    return later ? String(later.details.from_stage_id) : current;
  };
  const existing = leads.filter((l) => Date.parse(l.created_at) < end);
  const funnelCount = new Map<string, number>();
  for (const l of existing) bump(funnelCount, stageAtEnd(l.id, l.stage_id));

  const open = existing.filter((l) => stageById.get(stageAtEnd(l.id, l.stage_id))?.kind === "open");
  const reference = Math.min(Date.now(), end);
  const lastContact = (leadId: string, created: string) => {
    const times = real.filter((i) => i.lead_id === leadId && Date.parse(i.occurred_at) < end).map((i) => Date.parse(i.occurred_at));
    return times.length ? Math.max(...times) : Date.parse(created);
  };
  const stale = (agentId: string) =>
    open.filter((l) => l.assigned_agent_id === agentId && reference - lastContact(l.id, l.created_at) > config.stale_after_days * DAY).length;
  const neverContacted = open.filter((l) => !real.some((i) => i.lead_id === l.id && Date.parse(i.occurred_at) < end)).length;

  return {
    date,
    timezone: config.timezone,
    totals: {
      new_leads: newLeads.length,
      new_leads_by_channel: rows(byChannel, (k) => CHANNEL_NAMES[k as Channel] ?? k),
      new_unassigned: newLeads.filter((l) => !l.assigned_agent_id).length,
      interactions: dayReal.length,
      interactions_by_type: rows(byType, (k) => [...types.values()].find((t) => t.key === k)!.name),
      stage_changes: dayChanges.length,
      won,
      lost,
      lost_by_reason: rows(lostReasons, (k) => (k === "sin_motivo" ? "Sin motivo" : k)),
    },
    by_agent: agents.map((u) => ({
      agent: toAgent(u),
      new_leads: newLeads.filter((l) => l.assigned_agent_id === u.id).length,
      interactions: dayReal.filter((i) => i.author_id === u.id).length,
      stage_changes: dayChanges.filter((i) => i.author_id === u.id).length,
      stale_leads: stale(u.id),
    })),
    attention: {
      stale_after_days: config.stale_after_days,
      unassigned_leads: open.filter((l) => !l.assigned_agent_id).length,
      never_contacted_leads: neverContacted,
      inactive_agents: agents.filter((u) => u.role === "agent" && !dayReal.some((i) => i.author_id === u.id)).map(toAgent),
    },
    funnel: stages.map((s) => ({ stage: { id: s.id, name: s.name, position: s.position, kind: s.kind }, count: funnelCount.get(s.id) ?? 0 })),
  };
}
