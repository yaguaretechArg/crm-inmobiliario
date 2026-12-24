"use client";

import { useState } from "react";

import { ModuleGate } from "@/components/shell/module-gate";
import { Button, ButtonLink, Card, CardHeader, EmptyState, ErrorBox, Field, Input, PageHeader, Pill, Select, Spinner } from "@/components/ui";
import { errorText, useAgents, useDailyEmailConfig, useMe, useSendDailyEmailTest, useUpdateDailyEmailConfig } from "@/lib/api/queries";
import type { DailyEmailConfig } from "@/lib/api/types";
import { configProblem } from "@/lib/reports";

const ZONES: Array<[string, string]> = [
  ["America/Asuncion", "Paraguay (Asunción)"],
  ["America/Argentina/Buenos_Aires", "Argentina (Buenos Aires)"],
  ["America/Sao_Paulo", "Brasil (São Paulo)"],
];

function Settings({ saved }: { saved: DailyEmailConfig }) {
  const agents = useAgents();
  const save = useUpdateDailyEmailConfig();
  const test = useSendDailyEmailTest();
  const [draft, setDraft] = useState<DailyEmailConfig>(saved);
  const [days, setDays] = useState(String(saved.stale_after_days));
  const [justSaved, setJustSaved] = useState(false);

  const admins = (agents.data ?? []).filter((a) => a.role === "admin");
  const current = { ...draft, stale_after_days: Number(days) };
  const problem = configProblem(current);
  const dirty = JSON.stringify(current) !== JSON.stringify(saved);
  const zones = ZONES.some(([z]) => z === draft.timezone) ? ZONES : [...ZONES, [draft.timezone, draft.timezone] as [string, string]];

  const change = (patch: Partial<DailyEmailConfig>) => {
    setJustSaved(false);
    save.reset();
    setDraft((d) => ({ ...d, ...patch }));
  };
  const toggle = (id: string) => change({ recipient_ids: draft.recipient_ids.includes(id) ? draft.recipient_ids.filter((r) => r !== id) : [...draft.recipient_ids, id] });

  const onSave = async () => {
    if (problem) return;
    try {
      const done = await save.mutateAsync(current);
      setDraft(done);
      setDays(String(done.stale_after_days));
      setJustSaved(true);
    } catch {
      // The error is shown below from the mutation state.
    }
  };

  return (
    <div className="space-y-5">
      <Card>
        <CardHeader
          title="Mail diario"
          subtitle="Cada día les llega un resumen de lo que pasó con las consultas: lo nuevo, lo que falta atender y cómo viene cada asesor."
          action={<Pill tone={saved.enabled ? "ok" : "neutral"}>{saved.enabled ? "Activado" : "Apagado"}</Pill>}
        />
        <div className="space-y-5 p-4">
          <label className="flex items-center gap-2.5 text-body">
            <input type="checkbox" className="size-4 accent-[var(--brand)]" checked={draft.enabled} onChange={(e) => change({ enabled: e.target.checked })} />
            Mandar el resumen todos los días
          </label>

          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Hora de envío" hint="Es la hora de la zona que elegís al lado.">
              <Input type="time" value={draft.send_time} onChange={(e) => change({ send_time: e.target.value })} />
            </Field>
            <Field label="Zona horaria">
              <Select value={draft.timezone} onChange={(e) => change({ timezone: e.target.value })}>
                {zones.map(([zone, label]) => (
                  <option key={zone} value={zone}>
                    {label}
                  </option>
                ))}
              </Select>
            </Field>
          </div>

          <fieldset>
            <legend className="mb-1 text-small font-medium text-muted">Quién lo recibe</legend>
            {agents.isLoading ? (
              <Spinner />
            ) : admins.length === 0 ? (
              <p className="text-small text-faint">No hay administradores para elegir.</p>
            ) : (
              <div className="grid gap-1.5">
                {admins.map((a) => (
                  <label key={a.id} className="flex items-center gap-2.5 text-body">
                    <input type="checkbox" className="size-4 accent-[var(--brand)]" checked={draft.recipient_ids.includes(a.id)} onChange={() => toggle(a.id)} />
                    {a.name}
                  </label>
                ))}
              </div>
            )}
            <p className="mt-1 text-small text-faint">Llega al mail con el que cada persona entra al sistema. Solo pueden recibirlo los administradores.</p>
          </fieldset>

          <div className="max-w-xs">
            <Field label="Días sin contacto" hint="Una consulta abierta sin ningún contacto por más de estos días aparece como desatendida.">
              <Input type="number" inputMode="numeric" min={1} max={30} step={1} value={days} onChange={(e) => (setJustSaved(false), setDays(e.target.value))} />
            </Field>
          </div>

          {problem && dirty && <p className="text-small text-negative">{problem}</p>}
          {save.isError && <ErrorBox>{errorText(save.error)}</ErrorBox>}

          <div className="flex flex-wrap items-center gap-3">
            <Button variant="primary" disabled={!dirty || !!problem || save.isPending} onClick={onSave}>
              {save.isPending ? "Guardando…" : "Guardar cambios"}
            </Button>
            {justSaved && !dirty && (
              <span role="status" className="text-small text-muted">
                Guardado.
              </span>
            )}
          </div>
        </div>
      </Card>

      <Card>
        <CardHeader title="Probalo antes" subtitle="Te mandamos el resumen de hoy solo a vos, para ver cómo les va a llegar. No avisa a nadie más." />
        <div className="space-y-3 p-4">
          <div className="flex flex-wrap items-center gap-3">
            <Button disabled={test.isPending} onClick={() => test.mutate()}>
              {test.isPending ? "Enviando…" : "Enviarme uno de prueba"}
            </Button>
            {test.isSuccess && (
              <span role="status" className="text-small text-muted">
                Listo, te lo mandamos a {test.data.sent_to}. Puede tardar un par de minutos.
              </span>
            )}
          </div>
          {test.isError && <ErrorBox>{errorText(test.error)}</ErrorBox>}
          {dirty && <p className="text-small text-faint">El mail de prueba no usa los cambios que todavía no guardaste.</p>}
        </div>
      </Card>
    </div>
  );
}

function Screen() {
  const config = useDailyEmailConfig();
  if (config.isLoading) return <Spinner />;
  if (config.isError || !config.data) return <ErrorBox>{errorText(config.error)}</ErrorBox>;
  return <Settings saved={config.data} />;
}

export default function ReportsPage() {
  const me = useMe();
  return (
    <ModuleGate module="reports">
      <div className="space-y-5">
        <PageHeader title="Reportes" subtitle="Elegí cuándo y a quién les llega el resumen diario de consultas." />
        {me.isLoading ? (
          <Spinner />
        ) : me.data?.user.role !== "admin" ? (
          <Card>
            <EmptyState title="Solo un administrador puede ver los reportes" action={<ButtonLink href="/leads">Volver a los leads</ButtonLink>}>
              Pedile a un administrador que lo configure.
            </EmptyState>
          </Card>
        ) : (
          <Screen />
        )}
      </div>
    </ModuleGate>
  );
}
