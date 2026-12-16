"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState, type FormEvent } from "react";

import { Avatar, Button, Card, CardHeader, Chips, ErrorBox, Field, Input, PageHeader, Select, Spinner, Textarea } from "@/components/ui";
import { Icon } from "@/components/ui/icon";
import { assistantErrorText, missingText } from "@/components/domain/ai-proposal";
import { ApiError, errorText, useAgents, useClientByPhone, useCreateClient, useCreateLead, useDevelopments, useHasModule, useInteractionTypes, useLeadProposal, useLogInteraction, useMe, useUnits } from "@/lib/api/queries";
import { useDictation } from "@/lib/dictation";
import { keepPendingInteraction } from "@/lib/pending-interaction";
import type { Channel, LeadProposal, Operation } from "@/lib/api/types";
import { CHANNEL_LABEL, money, UNIT_STATUS_LABEL } from "@/lib/format";

/** Waits until typing stops before looking the phone up. */
function useDebounced<T>(value: T, ms = 350) {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setV(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return v;
}

const CHANNELS = Object.entries(CHANNEL_LABEL) as Array<[Channel, string]>;

/**
 * Manual intake of an inquiry (a call, a walk-in, a WhatsApp on a personal phone). The phone
 * goes first: if the client already exists in the organization the lead hangs from it, so the
 * same person never ends up twice. Prefills from ?desarrollo=, ?unidad= and ?telefono=.
 */
function NewLead() {
  const router = useRouter();
  const params = useSearchParams();
  const me = useMe();
  const agents = useAgents();
  const developments = useDevelopments("");
  const createClient = useCreateClient();
  const createLead = useCreateLead();

  const [phone, setPhone] = useState(params.get("telefono") ?? "");
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [channel, setChannel] = useState<Channel>("whatsapp");
  const [operation, setOperation] = useState<Operation>("compra");
  const [devId, setDevId] = useState(params.get("desarrollo") ?? "");
  const [unitId, setUnitId] = useState(params.get("unidad") ?? "");
  const [agentId, setAgentId] = useState<string | null>(null);
  const [note, setNote] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [tried, setTried] = useState(false);

  // Assistant: reads a pasted or dictated text and fills this same form. Nothing is saved until "Crear".
  const ai = useHasModule("ai_assistant");
  const propose = useLeadProposal();
  const [aiText, setAiText] = useState("");
  const [aiSource, setAiSource] = useState<"pegado" | "dictado">("pegado");
  const interactionTypes = useInteractionTypes();
  const logInteraction = useLogInteraction();
  const [aiTypeId, setAiTypeId] = useState("");
  const [aiMissing, setAiMissing] = useState<LeadProposal["missing"] | null>(null);
  const [aiError, setAiError] = useState<string | null>(null);
  // Fields the advisor picked by hand since the last proposal: a default is not a choice.
  const [touched, setTouched] = useState<Set<"channel" | "operation">>(new Set());
  const touch = (f: "channel" | "operation") => setTouched((t) => new Set(t).add(f));
  const dictation = useDictation((phrase) => {
    setAiSource("dictado");
    setAiText((t) => (t ? `${t} ${phrase}` : phrase));
  });

  const lookup = useClientByPhone(useDebounced(phone.trim()));
  const existing = lookup.data ?? null;
  const units = useUnits({ development_id: devId || undefined }, !!devId);

  // A unit prefilled from its page brings its development along.
  const prefUnit = useUnits({}, !!params.get("unidad") && !params.get("desarrollo"));
  useEffect(() => {
    const u = prefUnit.data?.find((x) => x.id === params.get("unidad"));
    if (u?.development_id && !devId) setDevId(u.development_id);
  }, [prefUnit.data, params, devId]);

  async function runAssistant() {
    setAiError(null);
    if (!aiText.trim()) return setAiError("Pegá o dictá la conversación primero.");
    try {
      const p = await propose.mutateAsync({ text: aiText, source: aiSource });
      if (p.client.phone) setPhone(p.client.phone);
      if (p.client.name) setName(p.client.name);
      if (p.client.email) setEmail(p.client.email);
      if (p.lead.channel) setChannel(p.lead.channel);
      if (p.lead.operation) setOperation(p.lead.operation);
      setDevId(p.lead.development_id ?? "");
      setUnitId(p.lead.unit_id ?? "");
      setNote(p.interaction.body ?? "");
      setAiTypeId(p.interaction.type_id);
      setAiMissing(p.missing);
      setTouched(new Set());
      setTried(false);
    } catch (err) {
      setAiError(assistantErrorText(err instanceof ApiError ? err.problem.code : undefined, errorText(err)));
    }
  }

  /** Throws the proposal away: nothing was saved, so it only clears the screen. */
  function discardProposal() {
    setAiText("");
    setAiSource("pegado");
    setAiMissing(null);
    setAiError(null);
    setAiTypeId("");
    setTouched(new Set());
    // Back to how the screen opened, which may have come from ?telefono=, ?desarrollo= or ?unidad=.
    setPhone(params.get("telefono") ?? "");
    setName("");
    setEmail("");
    setChannel("whatsapp");
    setOperation("compra");
    setDevId(params.get("desarrollo") ?? "");
    setUnitId(params.get("unidad") ?? "");
    setNote("");
    setError(null);
    setTried(false);
  }

  if (!me.data) return <Spinner />;
  const isAdmin = me.data.user.role === "admin";
  const assigned = agentId ?? (isAdmin ? "" : me.data.user.id);
  const digits = phone.replace(/\D/g, "");
  const phoneError = tried && digits.length < 6 ? "Cargá un teléfono con característica" : aiMissing?.includes("client.phone") && digits.length < 6 ? "No estaba en la conversación: cargalo vos." : undefined;
  const nameError = tried && !existing && !name.trim() ? "¿Cómo se llama?" : aiMissing?.includes("client.name") && !existing && !name.trim() ? "No estaba en la conversación: cargalo vos." : undefined;
  const channelMissing = aiMissing?.includes("lead.channel") && !touched.has("channel");
  const operationMissing = aiMissing?.includes("lead.operation") && !touched.has("operation");
  const propertyMissing = aiMissing?.includes("lead.property");
  const busy = createClient.isPending || createLead.isPending || logInteraction.isPending;

  async function submit(e: FormEvent) {
    e.preventDefault();
    setTried(true);
    setError(null);
    if (digits.length < 6 || (!existing && !name.trim())) return;
    try {
      let clientId = existing?.id;
      if (!clientId) {
        try {
          clientId = (await createClient.mutateAsync({ name: name.trim(), phone: phone.trim(), email: email.trim() || null })).id;
        } catch (err) {
          // Someone else created it a moment ago: use that one.
          if (err instanceof ApiError && err.problem.status === 409 && err.problem.detail) clientId = err.problem.detail;
          else throw err;
        }
      }
      const lead = await createLead.mutateAsync({
        client_id: clientId!,
        channel,
        operation,
        development_id: unitId ? null : devId || null,
        unit_id: unitId || null,
        assigned_agent_id: isAdmin ? assigned || null : undefined,
        created_via: aiMissing ? "ia" : undefined,
        // With the assistant the summary is logged with the kind of interaction it proposed (editable);
        // by hand it stays the first note.
        note: aiMissing && aiTypeId ? null : note.trim() || null,
      });
      if (aiMissing && aiTypeId && note.trim()) {
        // The lead already exists: if this fails, the summary goes along to its page to be logged there.
        try {
          await logInteraction.mutateAsync({ leadId: lead.id, body: { type_id: aiTypeId, body: note.trim() } });
        } catch {
          keepPendingInteraction(lead.id, { type_id: aiTypeId, body: note.trim() });
        }
      }
      router.push(`/leads/${lead.id}`);
    } catch (err) {
      setError(errorText(err));
    }
  }

  return (
    <form onSubmit={submit} noValidate className="mx-auto max-w-[760px] space-y-5">
      <PageHeader crumbs={[{ label: "Leads", href: "/leads" }, { label: "Nuevo" }]} title="Nuevo lead" subtitle="Cargá una consulta que llegó por teléfono, en persona o por un canal que todavía no está conectado." />

      {ai.enabled && (
        <Card className="anim-rise">
          <CardHeader title="Cargar con el asistente" subtitle="Pegá la conversación de WhatsApp o dictá un resumen. Armamos la carga y la revisás antes de guardar." />
          <div className="space-y-3 p-4">
            <Textarea
              value={aiText}
              onChange={(e) => {
                setAiText(e.target.value);
                setAiSource("pegado");
              }}
              placeholder="Pegá acá la conversación, o tocá el micrófono y contá qué pasó."
              aria-label="Conversación o resumen"
              className="min-h-32"
              maxLength={20000}
            />
            {dictation.listening && (
              <div className="anim-fade flex items-start gap-3 rounded-control border border-negative bg-surface p-3">
                <span className="listen-dot mt-1 inline-block h-3 w-3 shrink-0 rounded-full bg-negative" aria-hidden />
                <div className="min-w-0 flex-1">
                  <p className="flex items-center gap-2 text-body font-medium" role="status">
                    Escuchando…
                    <span className="flex h-4 items-center gap-0.5" aria-hidden>
                      {[0, 1, 2, 3].map((i) => (
                        <span key={i} className="listen-bar inline-block h-4 w-0.5 rounded-full bg-negative" style={{ "--i": i } as React.CSSProperties} />
                      ))}
                    </span>
                  </p>
                  <p className="break-words text-body text-muted">{dictation.interim || "Contá qué pasó; vamos pasando lo que decís a texto."}</p>
                </div>
              </div>
            )}
            {dictation.error && <p className="text-small text-negative">{dictation.error}</p>}
            {aiError && <ErrorBox>{aiError}</ErrorBox>}
            <div className="flex flex-wrap items-center gap-2">
              <Button type="button" variant="secondary" className="press" disabled={propose.isPending || !aiText.trim()} onClick={runAssistant}>
                <Icon name="spark" size={14} />
                {propose.isPending ? "Leyendo…" : "Armar la carga"}
              </Button>
              <Button type="button" onClick={dictation.toggle} disabled={!dictation.supported && !dictation.error}>
                <Icon name="mic" size={14} />
                {dictation.listening ? "Parar dictado" : "Dictar"}
              </Button>
              {aiMissing && (
                <Button type="button" variant="ghost" className="press" onClick={discardProposal}>
                  Descartar
                </Button>
              )}
              {!dictation.supported && <span className="text-small text-faint">Este navegador no dicta; usá el micrófono del teclado.</span>}
            </div>
            {aiMissing && (
              <p className="anim-fade rounded-control border border-brand bg-brand-soft p-3 text-body" role="status">
                {aiMissing.length ? `Revisá y completá: no encontramos ${missingText(aiMissing)}.` : "Armamos la carga. Revisala antes de guardar."} Nada se guarda hasta que toques «Crear»; «Descartar» borra la propuesta.
              </p>
            )}
          </div>
        </Card>
      )}

      <Card className="anim-rise">
        <CardHeader title="Cliente" subtitle="Empezá por el teléfono: si ya es cliente, lo encontramos." />
        <div className="grid grid-cols-1 gap-4 p-4 sm:grid-cols-2">
          <Field label="Teléfono" error={phoneError} hint="Con característica, como lo guardarías en WhatsApp.">
            <Input type="tel" inputMode="tel" autoComplete="tel" autoFocus value={phone} onChange={(e) => setPhone(e.target.value)} placeholder="+595 981 000 000" aria-invalid={!!phoneError} />
          </Field>

          {existing ? (
            <div key={existing.id} className="anim-fade flex items-center gap-3 self-start rounded-control border border-brand bg-brand-soft p-3 sm:mt-5">
              <Avatar name={existing.name} size={34} />
              <div className="min-w-0 flex-1">
                <p className="truncate font-medium">{existing.name}</p>
                <p className="text-small text-muted">
                  Ya es cliente · {existing.lead_count} {existing.lead_count === 1 ? "consulta" : "consultas"}
                  {existing.open_lead_count ? `, ${existing.open_lead_count} abierta${existing.open_lead_count === 1 ? "" : "s"}` : ""}
                </p>
              </div>
              <div className="flex flex-col items-end gap-1">
                <Link href={`/clientes/${existing.id}`} className="text-small text-brand-text hover:underline">
                  Ver ficha
                </Link>
                <button type="button" className="text-small text-muted hover:underline" onClick={() => setPhone("")}>
                  No es esta persona
                </button>
              </div>
            </div>
          ) : (
            <Field label="Nombre" error={nameError}>
              <Input autoComplete="name" value={name} onChange={(e) => setName(e.target.value)} placeholder="Nombre y apellido" aria-invalid={!!nameError} />
            </Field>
          )}

          {!existing && (
            <Field label="Email" hint="Opcional.">
              <Input type="email" autoComplete="email" value={email} onChange={(e) => setEmail(e.target.value)} placeholder="nombre@correo.com" />
            </Field>
          )}
        </div>
      </Card>

      <Card className="anim-rise" style={{ ["--i" as string]: 1 }}>
        <CardHeader title="Consulta" />
        <div className="space-y-4 p-4">
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-[minmax(0,1fr)_auto]">
            <div className="space-y-1">
              <p className="text-small font-medium text-muted">¿Por dónde llegó?</p>
              <Chips label="Canal" value={channel} options={CHANNELS} onChange={(v) => { setChannel(v); touch("channel"); }} />
              {channelMissing && <p className="text-small text-negative">No estaba en la conversación: elegilo vos.</p>}
            </div>
            <div className="space-y-1">
              <p className="text-small font-medium text-muted">Operación</p>
              <Chips
                label="Operación"
                value={operation}
                options={[
                  ["compra", "Compra"],
                  ["alquiler", "Alquiler"],
                ]}
                onChange={(v) => {
                  setOperation(v);
                  touch("operation");
                }}
              />
              {operationMissing && <p className="text-small text-negative">No estaba en la conversación: elegila vos.</p>}
            </div>
          </div>

          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <Field label="Desarrollo" error={propertyMissing && !devId ? "No estaba en la conversación: elegilo vos si lo sabés." : undefined} hint="Opcional: si todavía no sabe qué busca, dejalo vacío.">
              <Select
                value={devId}
                onChange={(e) => {
                  setDevId(e.target.value);
                  setUnitId("");
                }}
              >
                <option value="">Sin desarrollo</option>
                {(developments.data ?? []).map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.name} · {d.city}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Unidad" hint={devId ? `${units.data?.filter((u) => u.status === "disponible").length ?? "…"} disponibles` : "Elegí primero el desarrollo."}>
              <Select value={unitId} disabled={!devId} onChange={(e) => setUnitId(e.target.value)}>
                <option value="">Todo el desarrollo</option>
                {(units.data ?? []).map((u) => (
                  <option key={u.id} value={u.id} disabled={u.status === "vendido"}>
                    {u.code} · {u.title} · {u.status === "disponible" ? money(u.price, u.currency) : UNIT_STATUS_LABEL[u.status].toLowerCase()}
                  </option>
                ))}
              </Select>
            </Field>
          </div>

          {isAdmin && (
            <Field label="Asesor" hint="Sin asignar queda en la columna Nuevo para que alguien lo tome.">
              <Select value={assigned} onChange={(e) => setAgentId(e.target.value)}>
                <option value="">Sin asignar</option>
                {(agents.data ?? []).map((a) => (
                  <option key={a.id} value={a.id}>
                    {a.name}
                  </option>
                ))}
              </Select>
            </Field>
          )}

          {aiMissing && (
            <Field label="Cómo se registra" hint="El asistente propone el tipo; cambialo si no es ese.">
              <Select value={aiTypeId} onChange={(e) => setAiTypeId(e.target.value)}>
                {(interactionTypes.data ?? []).filter((t) => t.fields === "none").map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.name}
                  </option>
                ))}
              </Select>
            </Field>
          )}
          <Field label="Primera nota" hint="Queda como primera interacción del lead, con tu nombre.">
            <Textarea value={note} onChange={(e) => setNote(e.target.value)} placeholder="Qué preguntó, qué le interesa, cuándo volver a llamar…" />
          </Field>
        </div>
      </Card>

      {error && <ErrorBox>{error}</ErrorBox>}

      <div className="flex flex-wrap items-center justify-end gap-2">
        {!isAdmin && <p className="mr-auto text-small text-muted">Queda asignado a vos.</p>}
        <Button variant="ghost" onClick={() => router.back()}>
          Cancelar
        </Button>
        <Button type="submit" variant="primary" className="press" disabled={busy}>
          {busy ? "Creando…" : existing ? `Crear lead para ${existing.name.split(" ")[0]}` : "Crear cliente y lead"}
          {!busy && <Icon name="arrow" size={14} />}
        </Button>
      </div>
    </form>
  );
}

export default function Page() {
  return (
    <Suspense fallback={<Spinner />}>
      <NewLead />
    </Suspense>
  );
}
