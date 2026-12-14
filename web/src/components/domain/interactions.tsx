"use client";

import { useState, type FormEvent } from "react";

import { Button, Chips, EmptyState, ErrorBox, Field, Input, Select, Textarea } from "@/components/ui";
import { UserAvatar } from "@/components/ui/user-avatar";
import { Icon, type IconName } from "@/components/ui/icon";
import { errorText, useCreateInteraction } from "@/lib/api/queries";
import type { Interaction, InteractionType, Stage } from "@/lib/api/types";
import { ago, cn, money } from "@/lib/format";

const ICON: Record<string, IconName> = {
  nota: "note",
  llamada: "phone",
  mensaje: "chat",
  visita: "pin",
  presupuesto: "cash",
  financiacion: "calendar",
  oferta: "flag",
  cambio_etapa: "step",
  reasignacion: "users",
};
const iconFor = (key: string): IconName => ICON[key] ?? "note";

/** An agent in a reassignment entry: {id, name} or null (unassigned). The name is stored with the
 *  entry so someone who later left the agency (and is no longer in /agents) is still named; it is
 *  null when their user was deleted. */
export function agentName(ref: unknown): string {
  if (!ref || typeof ref !== "object") return "sin asignar";
  const name = (ref as { name?: unknown }).name;
  return typeof name === "string" && name.trim() ? name : "un asesor que ya no está";
}

const CURRENCIES = ["USD", "PYG", "ARS"] as const;
const PLACEHOLDER: Record<string, string> = {
  nota: "Algo para recordar de este lead…",
  llamada: "Qué hablaron, qué quedó pendiente…",
  mensaje: "Qué le mandaste o qué respondió…",
  visita: "Cómo fue la visita, quién vino, qué le gustó…",
};

const num = (s: string) => (s.trim() === "" ? NaN : Number(s.replace(/\./g, "").replace(",", ".")));
const fullDate = (iso: string) => new Intl.DateTimeFormat("es-AR", { dateStyle: "medium", timeStyle: "short" }).format(new Date(iso));
/** <input type="datetime-local"> wants local time without zone. */
const localNow = () => {
  const d = new Date();
  d.setMinutes(d.getMinutes() - d.getTimezoneOffset());
  return d.toISOString().slice(0, 16);
};

/**
 * What the agent logs after talking to the lead. The type decides the fields: amounts for a
 * quote or an offer, the plan for a financing proposal. The date defaults to now and can be
 * moved back for something that happened earlier (a call yesterday).
 */
export function InteractionComposer({ leadId, types, disabled, onCreated, initial }: { leadId: string; types: InteractionType[]; disabled?: boolean; onCreated: (id: string) => void; initial?: { type_id: string; body: string } | null }) {
  const usable = types.filter((t) => !t.system);
  const [typeId, setTypeId] = useState(initial && usable.some((t) => t.id === initial.type_id) ? initial.type_id : (usable[0]?.id ?? ""));
  const [body, setBody] = useState(initial?.body ?? "");
  const [amount, setAmount] = useState("");
  const [currency, setCurrency] = useState<(typeof CURRENCIES)[number]>("USD");
  const [down, setDown] = useState("");
  const [count, setCount] = useState("");
  const [installment, setInstallment] = useState("");
  const [plan, setPlan] = useState("");
  const [when, setWhen] = useState("");
  const [error, setError] = useState<string | null>(null);
  const create = useCreateInteraction(leadId);
  const type = usable.find((t) => t.id === typeId) ?? usable[0];
  if (!type) return null;

  const total = num(down) + num(count) * num(installment);

  function reset() {
    setBody("");
    setAmount("");
    setDown("");
    setCount("");
    setInstallment("");
    setPlan("");
    setWhen("");
  }

  function submit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    let details: Record<string, unknown> = {};
    if (type.fields === "none" && !body.trim()) return setError("Escribí qué pasó.");
    if (type.fields === "amount") {
      if (!(num(amount) > 0)) return setError("Cargá el monto.");
      details = { amount: num(amount), currency };
    }
    if (type.fields === "financing") {
      if (!(num(down) >= 0) || !(num(count) >= 1) || !(num(installment) > 0)) return setError("Completá anticipo, cuotas y valor de la cuota.");
      details = { plan_name: plan.trim() || null, down_payment: num(down), installments: num(count), installment: num(installment), currency };
    }
    create.mutate(
      { type_id: type.id, body: body.trim() || null, details, occurred_at: when ? new Date(when).toISOString() : null },
      {
        onSuccess: (it) => {
          reset();
          onCreated(it.id);
        },
        onError: (err) => setError(errorText(err)),
      },
    );
  }

  return (
    <form onSubmit={submit} className="space-y-3 border-b border-rule p-4">
      <Chips label="Tipo de interacción" value={type.id} disabled={disabled} onChange={setTypeId} options={usable.map((t) => [t.id, <span key={t.id} className="flex items-center gap-1.5"><Icon name={iconFor(t.key)} size={14} />{t.name}</span>])} />

      {type.fields === "amount" && (
        <div key="amount" className="anim-fade grid grid-cols-[minmax(0,1fr)_96px] gap-2 sm:max-w-[340px]">
          <Field label={type.key === "oferta" ? "Monto ofrecido" : "Monto"}>
            <Input inputMode="decimal" value={amount} onChange={(e) => setAmount(e.target.value)} placeholder="45.000" disabled={disabled} className="tabular" />
          </Field>
          <Field label="Moneda">
            <Select value={currency} onChange={(e) => setCurrency(e.target.value as typeof currency)} disabled={disabled}>
              {CURRENCIES.map((c) => <option key={c}>{c}</option>)}
            </Select>
          </Field>
        </div>
      )}

      {type.fields === "financing" && (
        <div key="financing" className="anim-fade space-y-2">
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-[minmax(0,1.4fr)_repeat(3,minmax(0,1fr))_90px]">
            <Field label="Plan">
              <Input value={plan} onChange={(e) => setPlan(e.target.value)} placeholder="Opcional" disabled={disabled} />
            </Field>
            <Field label="Anticipo">
              <Input inputMode="decimal" value={down} onChange={(e) => setDown(e.target.value)} placeholder="10.000" disabled={disabled} className="tabular" />
            </Field>
            <Field label="Cuotas">
              <Input inputMode="numeric" value={count} onChange={(e) => setCount(e.target.value)} placeholder="36" disabled={disabled} className="tabular" />
            </Field>
            <Field label="Valor cuota">
              <Input inputMode="decimal" value={installment} onChange={(e) => setInstallment(e.target.value)} placeholder="950" disabled={disabled} className="tabular" />
            </Field>
            <Field label="Moneda">
              <Select value={currency} onChange={(e) => setCurrency(e.target.value as typeof currency)} disabled={disabled}>
                {CURRENCIES.map((c) => <option key={c}>{c}</option>)}
              </Select>
            </Field>
          </div>
          {Number.isFinite(total) && total > 0 && <p className="anim-fade text-small text-muted">Total financiado: <strong className="tabular font-medium text-text">{money(total, currency)}</strong></p>}
        </div>
      )}

      <Textarea
        value={body}
        onChange={(e) => setBody(e.target.value)}
        disabled={disabled}
        aria-label="Detalle"
        className="min-h-16"
        placeholder={type.fields === "none" ? (PLACEHOLDER[type.key] ?? "Qué pasó…") : "Comentario (opcional)"}
      />

      {error && <ErrorBox>{error}</ErrorBox>}

      <div className="flex flex-wrap items-center justify-between gap-2">
        <label className="flex w-full items-center gap-2 text-small text-muted sm:w-auto">
          Cuándo
          <Input type="datetime-local" value={when} max={localNow()} onChange={(e) => setWhen(e.target.value)} disabled={disabled} className="h-8 min-w-0 flex-1 text-[13px] sm:w-auto sm:flex-none" aria-label="Cuándo pasó (vacío es ahora)" />
          {!when && <span className="text-faint">ahora</span>}
        </label>
        <Button type="submit" variant="primary" className="press" disabled={disabled || create.isPending}>
          {create.isPending ? "Guardando…" : `Registrar ${type.name.toLowerCase()}`}
        </Button>
      </div>
    </form>
  );
}

function Details({ it }: { it: Interaction }) {
  const d = it.details as Record<string, number | string | null>;
  if (it.type.fields === "amount" && typeof d.amount === "number")
    return <p className="tabular text-[15px] font-semibold">{money(d.amount, String(d.currency))}</p>;
  if (it.type.fields === "financing" && typeof d.installments === "number")
    return (
      <p className="text-[13.5px]">
        {d.plan_name && <span className="font-medium">{d.plan_name}: </span>}
        <span className="tabular">
          {money(Number(d.down_payment), String(d.currency))} de anticipo + {d.installments} cuotas de {money(Number(d.installment), String(d.currency))}
        </span>
      </p>
    );
  return null;
}

/** Everything that happened with the lead, newest first, with who did it and when. */
export function InteractionTimeline({ items, stages, fresh, showLead = false }: { items: Interaction[]; stages: Stage[]; fresh?: string | null; showLead?: boolean }) {
  if (items.length === 0) return <EmptyState title="Todavía no hay interacciones">Registrá la primera: una llamada, un mensaje o una visita.</EmptyState>;
  const stageName = (id: unknown) => stages.find((s) => s.id === id)?.name ?? "otra etapa";

  return (
    <ol className="relative px-4 py-3">
      <span aria-hidden className="absolute bottom-6 left-[31px] top-6 w-px bg-rule" />
      {items.map((it, i) => {
        const system = it.type.fields === "stage_change" || it.type.fields === "assignment";
        return (
          <li
            key={it.id}
            style={{ ["--i" as string]: i }}
            className={cn("relative flex gap-3 rounded-control px-1 py-2.5", it.id === fresh ? "anim-fresh" : "anim-rise")}
          >
            <span aria-hidden className={cn("relative z-10 mt-0.5 flex size-7 flex-none items-center justify-center rounded-full border", system ? "border-rule bg-raised text-faint" : "border-border bg-surface text-brand-text")}>
              <Icon name={iconFor(it.type.key)} size={14} />
            </span>
            <div className="min-w-0 flex-1 space-y-1">
              <p className="flex flex-wrap items-baseline gap-x-2 text-small text-muted">
                {it.type.fields === "assignment" ? (
                  <span>
                    <strong className="font-medium text-text">{it.author?.name ?? "Sistema"}</strong> pasó el lead de {agentName(it.details.from_agent)} a{" "}
                    <strong className="font-medium text-text">{agentName(it.details.to_agent)}</strong>
                  </span>
                ) : system ? (
                  <span>
                    <strong className="font-medium text-text">{it.author?.name ?? "Sistema"}</strong> movió el lead de {stageName(it.details.from_stage_id)} a{" "}
                    <strong className="font-medium text-text">{stageName(it.details.to_stage_id)}</strong>
                  </span>
                ) : (
                  <>
                    <strong className="font-medium text-text">{it.type.name}</strong>
                    {it.author && (
                      <span className="flex items-center gap-1">
                        <UserAvatar person={it.author} size={16} /> {it.author.name}
                      </span>
                    )}
                  </>
                )}
                <time dateTime={it.occurred_at} title={fullDate(it.occurred_at)} className="ml-auto text-faint">
                  {ago(it.occurred_at)}
                </time>
              </p>
              {showLead && it.lead_label && <p className="text-small text-faint">{it.lead_label}</p>}
              <Details it={it} />
              {it.body && <p className="whitespace-pre-line text-[13.5px] leading-relaxed">{it.body}</p>}
            </div>
          </li>
        );
      })}
    </ol>
  );
}
