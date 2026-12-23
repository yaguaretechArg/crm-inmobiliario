"use client";

import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";

import { BoardSkeleton, filterAgents, filtersFromParams, filtersToQuery, LeadCard, LeadFiltersBar, StagePill, isStale } from "@/components/domain/leads";
import { ButtonLink, Card, EmptyState, ErrorBox, PageHeader, Pill, Spinner } from "@/components/ui";
import { UserAvatar } from "@/components/ui/user-avatar";
import { Icon } from "@/components/ui/icon";
import { LostReasonDialog } from "@/components/domain/lost-reason";
import { errorText, useAgents, useDevelopments, useLeads, useMe, useStages, useUpdateLead, type LeadFilters } from "@/lib/api/queries";
import type { Lead, Stage } from "@/lib/api/types";
import { ago, CHANNEL_LABEL, cn } from "@/lib/format";
import { useFirstMount } from "@/lib/motion";

type View = "board" | "list";

function LeadsPage() {
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const filters = filtersFromParams(params);
  const view: View = params.get("vista") === "lista" ? "list" : "board";

  const me = useMe();
  const stages = useStages();
  const agents = useAgents();
  const developments = useDevelopments("");
  // The board shows every stage as a column, so the stage filter only applies to the list.
  const query: LeadFilters = view === "board" ? { ...filters, stage_id: undefined } : filters;
  const leads = useLeads(query);

  const setFilters = (f: LeadFilters) => {
    const q = filtersToQuery(f);
    const v = view === "list" ? `${q ? "&" : "?"}vista=lista` : "";
    router.replace(`${pathname}${q}${v}`, { scroll: false });
  };
  const setView = (v: View) => {
    const q = filtersToQuery(v === "board" ? { ...filters, stage_id: undefined } : filters);
    router.replace(`${pathname}${q}${v === "list" ? `${q ? "&" : "?"}vista=lista` : ""}`, { scroll: false });
  };

  const stageById = new Map((stages.data ?? []).map((s) => [s.id, s]));
  const total = leads.data?.length ?? 0;
  const stale = (leads.data ?? []).filter((l) => isStale(l, stageById.get(l.stage_id))).length;

  return (
    <div className="space-y-5">
      <PageHeader
        title="Leads"
        subtitle={leads.data ? `${total} ${total === 1 ? "lead" : "leads"}${stale ? ` · ${stale} sin contacto hace 7 días o más` : ""}` : " "}
        actions={
          <>
          <ButtonLink href="/leads/nuevo" variant="primary" className="press">
            <Icon name="plus" size={15} /> Nuevo lead
          </ButtonLink>
          {me.data?.user.role === "admin" && (
            <ButtonLink href="/leads/importar" className="press">
              Importar planilla
            </ButtonLink>
          )}
          <div role="tablist" aria-label="Vista" className="flex rounded-control border border-control bg-surface p-0.5">
            {(
              [
                ["board", "Tablero", "board"],
                ["list", "Lista", "list"],
              ] as const
            ).map(([v, label, icon]) => (
              <button
                key={v}
                role="tab"
                aria-selected={view === v}
                onClick={() => setView(v)}
                className={cn("press flex h-7 items-center gap-1.5 rounded-[5px] px-2.5 text-[13px] transition-colors duration-200", view === v ? "bg-brand-soft font-medium text-brand-text" : "text-muted hover:text-text")}
              >
                <Icon name={icon} size={14} /> {label}
              </button>
            ))}
          </div>
          </>
        }
      />

      <LeadFiltersBar value={filters} onChange={setFilters} stages={stages.data ?? []} agents={filterAgents(agents.data ?? [], leads.data ?? [])} developments={developments.data ?? []} showStage={view === "list"} meId={me.data?.user.id} />

      {leads.error ? (
        <ErrorBox>{errorText(leads.error)}</ErrorBox>
      ) : !leads.data || !stages.data || !me.data ? (
        view === "board" ? <BoardSkeleton /> : <Spinner />
      ) : view === "board" ? (
        <Board leads={leads.data} stages={stages.data} userId={me.data.user.id} isAdmin={me.data.user.role === "admin"} />
      ) : (
        <LeadTable leads={leads.data} stageById={stageById} />
      )}
    </div>
  );
}

function Board({ leads, stages, userId, isAdmin }: { leads: Lead[]; stages: Stage[]; userId: string; isAdmin: boolean }) {
  const update = useUpdateLead();
  const enter = useFirstMount();
  const [over, setOver] = useState<string | null>(null);
  const [dragging, setDragging] = useState<string | null>(null);
  // Optimistic stage while the PATCH runs, so the card lands where it was dropped.
  const [moved, setMoved] = useState<Record<string, string>>({});
  const [landed, setLanded] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const canMove = (l: Lead) => isAdmin || l.assigned_agent?.id === userId;
  const stageOf = (l: Lead) => moved[l.id] ?? l.stage_id;

  useEffect(() => {
    if (!landed) return;
    const t = setTimeout(() => setLanded(null), 700);
    return () => clearTimeout(t);
  }, [landed]);

  // A move to a "lost" stage waits here until the user says why (or skips the reason).
  const [askLost, setAskLost] = useState<{ leadId: string; stageId: string } | null>(null);

  const drop = (stageId: string, leadId: string) => {
    setOver(null);
    setDragging(null);
    const lead = leads.find((l) => l.id === leadId);
    if (!lead || stageOf(lead) === stageId) return;
    if (stages.find((s) => s.id === stageId)?.kind === "lost") {
      setAskLost({ leadId, stageId });
      return;
    }
    move(leadId, stageId);
  };

  const move = (leadId: string, stageId: string, lostReason?: string | null) => {
    setError(null);
    setMoved((m) => ({ ...m, [leadId]: stageId }));
    setLanded(leadId);
    const forget = () =>
      setMoved((m) => {
        const { [leadId]: _, ...rest } = m;
        return rest;
      });
    update.mutate(
      { id: leadId, patch: lostReason ? { stage_id: stageId, lost_reason: lostReason } : { stage_id: stageId } },
      {
        onSuccess: forget,
        onError: (e) => {
          forget();
          setError(errorText(e));
        },
      },
    );
  };

  return (
    <div className="space-y-3">
      {error && <ErrorBox>{error}</ErrorBox>}
      {askLost && (
        <LostReasonDialog
          clientName={leads.find((l) => l.id === askLost.leadId)?.client.name ?? "El lead"}
          onCancel={() => setAskLost(null)}
          onConfirm={(reason) => {
            const { leadId, stageId } = askLost;
            setAskLost(null);
            move(leadId, stageId, reason);
          }}
        />
      )}
      <p className="text-small text-faint">
        <span className="pointer-coarse:hidden">Arrastrá una tarjeta para cambiarla de etapa.</span>
        <span className="hidden pointer-coarse:inline">Deslizá de costado para ver cada etapa. Para cambiar una tarjeta de etapa, tocá «Mover».</span>
        {!isAdmin && " Podés mover solo los leads que tenés asignados."}
      </p>
      {/* On phones each column snaps into place while swiping sideways. */}
      <div className="-mx-4 snap-x snap-mandatory scroll-px-4 overflow-x-auto overscroll-x-contain px-4 pb-2 md:-mx-7 md:snap-none md:px-7">
        <div className="flex min-w-max gap-3">
          {stages.map((s, col) => {
            const items = leads.filter((l) => stageOf(l) === s.id);
            const isOver = over === s.id;
            return (
              <section
                key={s.id}
                aria-label={s.name}
                onDragOver={(e) => {
                  e.preventDefault();
                  setOver(s.id);
                }}
                onDragLeave={(e) => {
                  if (!e.currentTarget.contains(e.relatedTarget as Node)) setOver((o) => (o === s.id ? null : o));
                }}
                onDrop={(e) => {
                  e.preventDefault();
                  drop(s.id, e.dataTransfer.getData("text/plain"));
                }}
                className={cn(
                  "flex w-[min(272px,78vw)] snap-start flex-col rounded-card border md:w-[248px] transition-[background-color,border-color,transform] duration-200 ease-[var(--ease-out)]",
                  isOver ? "-translate-y-0.5 border-brand bg-brand-soft" : "border-border bg-raised",
                )}
              >
                <header className="flex items-center justify-between px-3 py-2.5">
                  <StagePill stage={s} />
                  <span key={items.length} className={cn("tabular text-small text-muted", !enter && "anim-pop")}>
                    {items.length}
                  </span>
                </header>
                <div className="flex min-h-24 flex-col gap-2 px-2 pb-2">
                  {items.map((l, i) => (
                    <div key={l.id} className="relative">
                      <LeadCard
                        lead={l}
                        stage={s}
                        index={col * 2 + i}
                        enter={enter}
                        landed={landed === l.id}
                        dragging={dragging === l.id}
                        draggable={canMove(l)}
                        onDragStart={() => setDragging(l.id)}
                        onDragEnd={() => {
                          setDragging(null);
                          setOver(null);
                        }}
                      />
                      {canMove(l) && <MoveTo stages={stages} current={stageOf(l)} onMove={(id) => drop(id, l.id)} />}
                    </div>
                  ))}
                  {isOver && dragging && stageOf(leads.find((l) => l.id === dragging)!) !== s.id ? (
                    <div aria-hidden className="anim-fade h-14 rounded-control border-2 border-dashed border-brand-text/40" />
                  ) : (
                    items.length === 0 && <p className="px-1 py-4 text-center text-small text-faint">Sin leads</p>
                  )}
                </div>
              </section>
            );
          })}
        </div>
      </div>
    </div>
  );
}

/**
 * Touch screens cannot drag cards between columns, so each card the user may move gets a
 * "Mover" chip that opens the phone's own picker with the stages.
 */
function MoveTo({ stages, current, onMove }: { stages: Stage[]; current: string; onMove: (stageId: string) => void }) {
  return (
    <label className="press absolute bottom-2 right-2 hidden h-7 items-center gap-1 rounded-full border border-control bg-surface pl-2.5 pr-2 text-small font-medium text-text pointer-coarse:flex">
      Mover
      <Icon name="chevron" size={12} />
      <select aria-label="Mover a otra etapa" value={current} onChange={(e) => onMove(e.target.value)} className="absolute inset-0 cursor-pointer opacity-0">
        {stages.map((s) => (
          <option key={s.id} value={s.id}>
            {s.name}
          </option>
        ))}
      </select>
    </label>
  );
}

function LeadTable({ leads, stageById }: { leads: Lead[]; stageById: Map<string, Stage> }) {
  if (leads.length === 0)
    return (
      <Card>
        <EmptyState title="No hay leads con estos filtros">Probá sacando algún filtro.</EmptyState>
      </Card>
    );
  return (
    <>
      {/* Phones: one row per lead with what matters to decide who to call. */}
      <Card className="md:hidden">
        <ul>
          {leads.map((l, i) => {
            const st = stageById.get(l.stage_id);
            return (
              <li key={l.id} style={{ ["--i" as string]: i }} className="anim-rise border-b border-rule last:border-0">
                <Link href={`/leads/${l.id}`} className="block space-y-1 px-4 py-3 active:bg-raised">
                  <span className="flex items-start justify-between gap-2">
                    <span className="min-w-0 truncate font-medium">{l.client.name}</span>
                    <StagePill stage={st} />
                  </span>
                  <span className="block truncate text-small text-muted">{l.property?.label ?? "Sin inmueble"}</span>
                  <span className="flex flex-wrap items-center gap-1.5 text-small text-muted">
                    {l.assigned_agent ? l.assigned_agent.name : <Pill tone="warn">Sin asignar</Pill>}
                    <span aria-hidden>·</span>
                    {CHANNEL_LABEL[l.channel]}
                    <span aria-hidden>·</span>
                    <span className={cn(isStale(l, st) && "font-medium text-[var(--warning)]")}>{ago(l.last_interaction_at ?? l.created_at)}</span>
                  </span>
                </Link>
              </li>
            );
          })}
        </ul>
      </Card>
      <Card className="hidden overflow-x-auto md:block">
        <table className="w-full min-w-[760px] text-left text-[13.5px]">
          <thead className="border-b border-rule text-small text-muted">
            <tr>
              <th className="px-4 py-2.5 font-medium">Cliente</th>
              <th className="px-3 py-2.5 font-medium">Inmueble</th>
              <th className="px-3 py-2.5 font-medium">Etapa</th>
              <th className="px-3 py-2.5 font-medium">Asesor</th>
              <th className="px-3 py-2.5 font-medium">Canal</th>
              <th className="px-3 py-2.5 font-medium">Último contacto</th>
            </tr>
          </thead>
          <tbody>
            {leads.map((l, i) => {
              const st = stageById.get(l.stage_id);
              return (
                <tr key={l.id} style={{ ["--i" as string]: i }} className="anim-rise border-b border-rule transition-colors duration-150 last:border-0 hover:bg-raised">
                  <td className="px-4 py-2.5">
                    <Link href={`/leads/${l.id}`} className="font-medium hover:underline">
                      {l.client.name}
                    </Link>
                    <div className="text-small text-muted">{l.client.phone}</div>
                  </td>
                  <td className="max-w-[240px] truncate px-3 py-2.5">{l.property?.label ?? <span className="text-faint">Sin inmueble</span>}</td>
                  <td className="px-3 py-2.5">
                    <StagePill stage={st} />
                  </td>
                  <td className="px-3 py-2.5">
                    {l.assigned_agent ? (
                      <span className="flex items-center gap-2">
                        <UserAvatar person={l.assigned_agent} size={22} /> {l.assigned_agent.name}
                      </span>
                    ) : (
                      <Pill tone="warn">Sin asignar</Pill>
                    )}
                  </td>
                  <td className="px-3 py-2.5">{CHANNEL_LABEL[l.channel]}</td>
                  <td className={cn("px-3 py-2.5", isStale(l, st) && "font-medium text-[var(--warning)]")}>{ago(l.last_interaction_at ?? l.created_at)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </Card>
    </>
  );
}

export default function Page() {
  return (
    <Suspense fallback={<Spinner />}>
      <LeadsPage />
    </Suspense>
  );
}
