"use client";

import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useMemo } from "react";

import { StagePill } from "@/components/domain/leads";
import { Card, CardHeader, EmptyState, ErrorBox, Input, PageHeader, Select, Spinner } from "@/components/ui";
import { UserAvatar } from "@/components/ui/user-avatar";
import { errorText, useLeads, useMe, useStages, type LeadFilters } from "@/lib/api/queries";
import { ago, CHANNEL_LABEL, cn, daysSince, STALE_DAYS } from "@/lib/format";
import { countByAgent, countByChannel, countByStage, periodRange, PERIOD_LABEL, STALE_DAY_OPTIONS, staleLeads, type Count, type PeriodKey } from "@/lib/panel";

const PERIODS = Object.keys(PERIOD_LABEL) as PeriodKey[];

function PanelPage() {
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();

  const periodParam = params.get("periodo") as PeriodKey | null;
  const period: PeriodKey = periodParam && PERIODS.includes(periodParam) ? periodParam : "todo";
  const from = params.get("desde") ?? "";
  const to = params.get("hasta") ?? "";
  const daysParam = Number(params.get("dias"));
  const days = Number.isInteger(daysParam) && daysParam >= 1 && daysParam <= 365 ? daysParam : STALE_DAYS;

  const setParams = (patch: Record<string, string | null>) => {
    const p = new URLSearchParams(params.toString());
    for (const [k, v] of Object.entries(patch)) {
      if (v) p.set(k, v);
      else p.delete(k);
    }
    const q = p.toString();
    router.replace(q ? `${pathname}?${q}` : pathname, { scroll: false });
  };

  const me = useMe();
  const stages = useStages();
  const isAdmin = me.data?.user.role === "admin";
  // An advisor sees the panel with their own leads; the admin sees everyone's.
  const scope: LeadFilters = me.data && !isAdmin ? { agent_id: me.data.user.id } : {};
  const range = useMemo(() => periodRange(period, new Date(), { from, to }), [period, from, to]);
  const invalidRange = period === "rango" && !!from && !!to && from > to;

  // The counters follow the period; the "no follow-up" list does not (an old lead stays on it).
  const inPeriod = useLeads({ ...scope, ...(invalidRange ? {} : range) });
  const all = useLeads(scope);

  const ready = me.data && stages.data && inPeriod.data && all.data;
  const stageById = new Map((stages.data ?? []).map((s) => [s.id, s]));
  const stale = ready ? staleLeads(all.data!, stageById, days) : [];
  const error = me.error ?? stages.error ?? inPeriod.error ?? all.error;

  return (
    <div className="space-y-5">
      <PageHeader title="Panel" subtitle={me.data ? (isAdmin ? "Consultas de todo el equipo" : "Tus consultas") : " "} />

      <div className="flex flex-wrap items-end gap-3">
        <div role="group" aria-label="Período" className="flex flex-wrap rounded-control border border-control bg-surface p-0.5">
          {PERIODS.map((k) => (
            <button
              key={k}
              aria-pressed={period === k}
              onClick={() => setParams({ periodo: k === "todo" ? null : k, ...(k === "rango" ? {} : { desde: null, hasta: null }) })}
              className={cn("press h-7 rounded-[5px] px-2.5 text-[13px] transition-colors duration-200", period === k ? "bg-brand-soft font-medium text-brand-text" : "text-muted hover:text-text")}
            >
              {PERIOD_LABEL[k]}
            </button>
          ))}
        </div>
        {period === "rango" && (
          <div className="flex items-center gap-2 text-small text-muted">
            <label className="flex items-center gap-1.5">
              Desde
              <Input type="date" aria-label="Desde" value={from} max={to || undefined} onChange={(e) => setParams({ desde: e.target.value || null })} className="w-auto" />
            </label>
            <label className="flex items-center gap-1.5">
              Hasta
              <Input type="date" aria-label="Hasta" value={to} min={from || undefined} onChange={(e) => setParams({ hasta: e.target.value || null })} className="w-auto" />
            </label>
          </div>
        )}
      </div>
      {invalidRange && <ErrorBox>La fecha «Hasta» es anterior a «Desde».</ErrorBox>}

      {error ? (
        <ErrorBox>{errorText(error)}</ErrorBox>
      ) : !ready ? (
        <Spinner />
      ) : (
        <>
          <div className="grid grid-cols-2 gap-3">
            <Stat label="Consultas" value={inPeriod.data!.length} hint={period === "todo" ? "en total" : PERIOD_LABEL[period].toLowerCase()} />
            <Stat label="Sin seguimiento" value={stale.length} hint={`${days} días o más sin contacto`} warn={stale.length > 0} />
          </div>

          <div className="grid gap-3 lg:grid-cols-3">
            <Breakdown title="Por etapa" rows={countByStage(inPeriod.data!, stages.data!)} />
            <Breakdown title={isAdmin ? "Por asesor" : "Tus consultas por asesor"} rows={countByAgent(inPeriod.data!)} />
            <Breakdown title="Por canal" rows={countByChannel(inPeriod.data!, CHANNEL_LABEL)} />
          </div>

          <Card>
            <CardHeader
              title="Sin seguimiento"
              subtitle="Consultas abiertas sin contacto reciente, sin importar el período"
              action={
                <label className="flex items-center gap-2 text-small text-muted">
                  Sin contacto hace
                  <Select aria-label="Días sin contacto" value={String(days)} onChange={(e) => setParams({ dias: e.target.value === String(STALE_DAYS) ? null : e.target.value })} className="w-auto">
                    {[...new Set<number>([...STALE_DAY_OPTIONS, days])].sort((a, b) => a - b).map((d) => (
                      <option key={d} value={d}>
                        {d} días o más
                      </option>
                    ))}
                  </Select>
                </label>
              }
            />
            {stale.length === 0 ? (
              <EmptyState title="Todo al día">No hay consultas sin contacto hace {days} días o más.</EmptyState>
            ) : (
              <ul>
                {stale.map((l) => (
                  <li key={l.id} className="border-t border-rule">
                    <Link href={`/leads/${l.id}`} className="flex flex-wrap items-center gap-x-3 gap-y-1 px-4 py-3 hover:bg-raised">
                      <span className="min-w-0 flex-1 basis-40">
                        <span className="block truncate font-medium">{l.client.name}</span>
                        <span className="block truncate text-small text-muted">{l.property?.label ?? "Sin inmueble"}</span>
                      </span>
                      <StagePill stage={stageById.get(l.stage_id)} />
                      <span className="flex items-center gap-1.5 text-small text-muted">
                        {l.assigned_agent ? (
                          <>
                            <UserAvatar person={l.assigned_agent} size={20} /> {l.assigned_agent.name}
                          </>
                        ) : (
                          "Sin asignar"
                        )}
                      </span>
                      <span className="text-small font-medium text-[var(--warning)]" title={ago(l.last_interaction_at ?? l.created_at)}>
                        {daysSince(l.last_interaction_at ?? l.created_at)} días sin contacto
                      </span>
                    </Link>
                  </li>
                ))}
              </ul>
            )}
          </Card>
        </>
      )}
    </div>
  );
}

function Stat({ label, value, hint, warn }: { label: string; value: number; hint: string; warn?: boolean }) {
  return (
    <Card className="px-4 py-3">
      <p className="text-small text-muted">{label}</p>
      <p className={cn("tabular text-[28px] font-semibold leading-tight", warn && "text-[var(--warning)]")}>{value}</p>
      <p className="text-small text-faint">{hint}</p>
    </Card>
  );
}

function Breakdown({ title, rows }: { title: string; rows: Count[] }) {
  const max = Math.max(1, ...rows.map((r) => r.count));
  return (
    <Card>
      <CardHeader title={title} />
      {rows.length === 0 ? (
        <p className="px-4 pb-4 text-small text-faint">Sin consultas en este período.</p>
      ) : (
        <ul className="space-y-2.5 px-4 pb-4">
          {rows.map((r) => (
            <li key={r.key}>
              <div className="flex items-baseline justify-between gap-2 text-[13.5px]">
                <span className="truncate">{r.label}</span>
                <span className="tabular font-medium">{r.count}</span>
              </div>
              <div aria-hidden className="mt-1 h-1.5 rounded-full bg-raised">
                <div className="h-full rounded-full bg-brand" style={{ width: `${(r.count / max) * 100}%` }} />
              </div>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

export default function Page() {
  return (
    <Suspense fallback={<Spinner />}>
      <PanelPage />
    </Suspense>
  );
}
