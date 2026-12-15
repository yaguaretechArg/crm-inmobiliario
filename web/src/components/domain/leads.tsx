"use client";

import Link from "next/link";

import { Input, Pill, Select, type Tone } from "@/components/ui";
import { UserAvatar } from "@/components/ui/user-avatar";
import { Icon } from "@/components/ui/icon";
import type { LeadFilters } from "@/lib/api/queries";
import type { Agent, Channel, Development, Lead, Stage } from "@/lib/api/types";
import { ago, CHANNEL_LABEL, cn, daysSince, STALE_DAYS } from "@/lib/format";

export function stageTone(stage: Stage | undefined): Tone {
  if (!stage) return "neutral";
  if (stage.kind === "won") return "ok";
  if (stage.kind === "lost") return "bad";
  return stage.position === 0 ? "info" : "brand";
}

export function StagePill({ stage }: { stage: Stage | undefined }) {
  return <Pill tone={stageTone(stage)}>{stage?.name ?? "—"}</Pill>;
}

/** Open lead with no contact for STALE_DAYS or more. */
export function isStale(lead: Lead, stage: Stage | undefined, now = Date.now(), days = STALE_DAYS) {
  if (stage && stage.kind !== "open") return false;
  const d = daysSince(lead.last_interaction_at ?? lead.created_at, now);
  return d !== null && d >= days;
}

export function LeadCard({
  lead,
  stage,
  draggable,
  dragging,
  landed,
  index = 0,
  enter,
  onDragStart,
  onDragEnd,
}: {
  lead: Lead;
  stage?: Stage;
  draggable?: boolean;
  /** This card is the one being dragged. */
  dragging?: boolean;
  /** This card was just dropped in its column. */
  landed?: boolean;
  /** Position in the column, for the first stagger. */
  index?: number;
  enter?: boolean;
  onDragStart?: () => void;
  onDragEnd?: () => void;
}) {
  const stale = isStale(lead, stage);
  return (
    <Link
      href={`/leads/${lead.id}`}
      draggable={draggable}
      onDragStart={(e) => {
        e.dataTransfer.setData("text/plain", lead.id);
        e.dataTransfer.effectAllowed = "move";
        onDragStart?.();
      }}
      onDragEnd={() => onDragEnd?.()}
      style={{ ["--i" as string]: index }}
      className={cn(
        "lift block rounded-control border border-border bg-surface p-2.5 hover:border-control",
        draggable && "cursor-grab active:cursor-grabbing",
        dragging && "scale-[0.97] opacity-40",
        landed ? "anim-land" : enter && "anim-rise",
      )}
    >
      <div className="flex items-start justify-between gap-2">
        <p className="min-w-0 truncate font-medium">{lead.client.name}</p>
        {lead.assigned_agent ? <UserAvatar person={lead.assigned_agent} size={22} /> : <Pill tone="warn">Sin asignar</Pill>}
      </div>
      <p className="mt-0.5 truncate text-small text-muted">{lead.property?.label ?? "Sin inmueble"}</p>
      <div className="mt-2 flex flex-wrap items-center gap-1.5 text-small text-muted">
        <span>{CHANNEL_LABEL[lead.channel]}</span>
        <span aria-hidden>·</span>
        <span className={cn(stale && "font-medium text-[var(--warning)]")}>
          {stale && <Icon name="alert" size={12} className="mr-0.5 inline align-[-1px]" />}
          {ago(lead.last_interaction_at ?? lead.created_at)}
        </span>
      </div>
    </Link>
  );
}

/** Board-shaped placeholder while leads load. */
export function BoardSkeleton({ columns = 5 }: { columns?: number }) {
  return (
    <div role="status" aria-label="Cargando leads" className="flex gap-3 overflow-hidden">
      {Array.from({ length: columns }, (_, c) => (
        <div key={c} className="flex w-[248px] flex-none flex-col gap-2 rounded-card border border-border bg-raised p-2">
          <div className="skeleton mx-1 my-1.5 h-5 w-24 rounded-full" />
          {Array.from({ length: 3 - (c % 3) }, (_, i) => (
            <div key={i} className="skeleton h-[74px]" style={{ animationDelay: `${(c + i) * 90}ms` }} />
          ))}
        </div>
      ))}
    </div>
  );
}

export function LeadFiltersBar({
  value,
  onChange,
  stages,
  agents,
  developments,
  showStage,
  meId,
}: {
  value: LeadFilters;
  onChange: (f: LeadFilters) => void;
  stages: Stage[];
  agents: Agent[];
  developments: Development[];
  showStage: boolean;
  /** The signed-in user's id; enables the "Mis leads" shortcut. */
  meId?: string;
}) {
  const set = (patch: Partial<LeadFilters>) => onChange({ ...value, ...patch });
  return (
    <div className="grid grid-cols-2 gap-2 sm:flex sm:flex-wrap">
      <div className="relative col-span-2 min-w-[200px] flex-1">
        <Icon name="search" className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-faint" />
        <Input aria-label="Buscar por nombre o teléfono" placeholder="Buscar por nombre o teléfono" className="pl-8" value={value.q ?? ""} onChange={(e) => set({ q: e.target.value || undefined })} />
      </div>
      {meId && (
        <button
          type="button"
          aria-pressed={value.agent_id === meId}
          onClick={() => set({ agent_id: value.agent_id === meId ? undefined : meId })}
          className={cn(
            "h-[var(--control-height)] rounded-control border px-3 text-[13.5px] font-medium transition-colors",
            value.agent_id === meId ? "border-brand bg-brand text-brand-ink" : "border-control bg-surface text-muted hover:bg-raised",
          )}
        >
          Mis leads
        </button>
      )}
      {showStage && (
        <Select aria-label="Etapa" className="w-full sm:w-auto" value={value.stage_id ?? ""} onChange={(e) => set({ stage_id: e.target.value || undefined })}>
          <option value="">Etapa: todas</option>
          {stages.map((s) => (
            <option key={s.id} value={s.id}>
              {s.name}
            </option>
          ))}
        </Select>
      )}
      <Select aria-label="Asesor" className="w-full sm:w-auto" value={value.agent_id ?? ""} onChange={(e) => set({ agent_id: e.target.value || undefined })}>
        <option value="">Asesor: todos</option>
        <option value="none">Sin asignar</option>
        {agents.map((a) => (
          <option key={a.id} value={a.id}>
            {a.name}
          </option>
        ))}
      </Select>
      <Select aria-label="Canal" className="w-full sm:w-auto" value={value.channel ?? ""} onChange={(e) => set({ channel: (e.target.value || undefined) as Channel | undefined })}>
        <option value="">Canal: todos</option>
        {Object.entries(CHANNEL_LABEL).map(([k, v]) => (
          <option key={k} value={k}>
            {v}
          </option>
        ))}
      </Select>
      <Select aria-label="Inmueble" className="w-full sm:w-auto sm:max-w-[220px]" value={value.development_id ?? ""} onChange={(e) => set({ development_id: e.target.value || undefined, unit_id: undefined })}>
        <option value="">Inmueble: todos</option>
        {developments.map((d) => (
          <option key={d.id} value={d.id}>
            {d.name}
          </option>
        ))}
      </Select>
    </div>
  );
}

/**
 * Agents for the "Asesor" filter: the active ones (/agents) plus anyone who left but still has
 * leads in view, so the admin can find those leads to reassign them.
 */
export function filterAgents(agents: Agent[], leads: Lead[]): Agent[] {
  const active = new Set(agents.map((a) => a.id));
  const departed = new Map<string, Agent>();
  for (const l of leads) {
    const a = l.assigned_agent;
    if (a && !active.has(a.id)) departed.set(a.id, { ...a, name: `${a.name} (dado de baja)` });
  }
  return [...agents, ...[...departed.values()].sort((x, y) => x.name.localeCompare(y.name, "es"))];
}

/** Reads/writes lead filters in the URL so a filtered view can be shared or reloaded. */
export function filtersFromParams(p: URLSearchParams): LeadFilters {
  const f: LeadFilters = {};
  for (const k of ["stage_id", "agent_id", "channel", "development_id", "unit_id", "q", "created_from", "created_to"] as const) {
    const v = p.get(k);
    if (v) (f as Record<string, string>)[k] = v;
  }
  return f;
}

export function filtersToQuery(f: LeadFilters): string {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(f)) if (v) p.set(k, String(v));
  const s = p.toString();
  return s ? `?${s}` : "";
}

/**
 * The pipeline as a track: open stages in order, then the win. The fill slides to the
 * current stage when it changes; a lost lead shows the track empty with its reason.
 */
export function StageTrack({ stages, currentId, onPick, disabled }: { stages: Stage[]; currentId: string; onPick?: (id: string) => void; disabled?: boolean }) {
  const path = [...stages].filter((s) => s.kind !== "lost").sort((a, b) => (a.kind === "won" ? 1 : 0) - (b.kind === "won" ? 1 : 0) || a.position - b.position);
  const lost = stages.find((s) => s.kind === "lost");
  const idx = path.findIndex((s) => s.id === currentId);
  const isLost = lost?.id === currentId;
  const ratio = idx <= 0 ? 0 : idx / (path.length - 1);

  return (
    <div className="-mx-1 overflow-x-auto px-1 pb-1">
      <ol className="relative grid min-w-[300px]" style={{ gridTemplateColumns: `repeat(${path.length}, minmax(0, 1fr))` }}>
        {/* Track and fill run between the first and last dot centers. */}
        <span aria-hidden className="absolute top-[11px] h-[3px] rounded-full bg-active" style={{ left: `${50 / path.length}%`, right: `${50 / path.length}%` }}>
          <span
            className={cn("absolute inset-0 origin-left rounded-full transition-transform duration-700 ease-[var(--ease-out)]", path[idx]?.kind === "won" ? "bg-positive" : "bg-brand")}
            style={{ transform: `scaleX(${isLost ? 0 : ratio})` }}
          />
        </span>
        {path.map((s, i) => {
          const done = !isLost && i < idx;
          const current = !isLost && i === idx;
          const won = s.kind === "won";
          return (
            <li key={s.id} className="relative flex flex-col items-center gap-1.5 text-center">
              <button
                type="button"
                disabled={disabled || current}
                onClick={() => onPick?.(s.id)}
                aria-current={current ? "step" : undefined}
                aria-label={`Pasar a ${s.name}`}
                className={cn(
                  "press relative z-10 grid size-[25px] place-items-center rounded-full border-2 transition-[background-color,border-color,transform] duration-300 ease-[var(--ease-out)] enabled:hover:scale-110 disabled:cursor-default",
                  current ? (won ? "border-positive bg-positive text-white" : "border-brand bg-brand text-brand-ink") : done ? "border-brand bg-brand text-brand-ink" : "border-control bg-surface text-faint",
                )}
              >
                {current && <span key={currentId} aria-hidden className="track-ping absolute inset-0 rounded-full" />}
                {done ? (
                  <svg viewBox="0 0 12 12" className="size-3" fill="none" stroke="currentColor" strokeWidth={2} aria-hidden>
                    <path d="M2.5 6.2 5 8.5l4.5-5" />
                  </svg>
                ) : (
                  <span className="text-[11px] font-semibold">{i + 1}</span>
                )}
              </button>
              <span className={cn("max-w-[11ch] text-[11px] leading-tight sm:text-[12px] transition-colors duration-300", current ? "font-semibold text-text" : done ? "text-muted" : "text-faint")}>{s.name}</span>
            </li>
          );
        })}
      </ol>
      {isLost && lost && (
        <p className="anim-fade mt-3 text-small font-medium text-negative">Lead {lost.name.toLowerCase()}: quedó fuera del recorrido.</p>
      )}
    </div>
  );
}
