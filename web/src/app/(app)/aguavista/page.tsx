"use client";

import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useMemo, useRef, useState } from "react";

import { StagePill } from "@/components/domain/leads";
import { UnitStatusPill } from "@/components/domain/units";
import { ModuleGate } from "@/components/shell/module-gate";
import { Button, Card, ErrorBox, Facts, Input, PageHeader, Pill, Select, Spinner } from "@/components/ui";
import { errorText, useAguavistaLots, useMe, useAguavistaPlan, useLeads, useStages, useUpdateAguavistaLot } from "@/lib/api/queries";
import type { AguavistaLot, AguavistaPlan, UnitStatus } from "@/lib/api/types";
import { ago, money, UNIT_STATUS_LABEL } from "@/lib/format";
import { useCountUp } from "@/lib/motion";
import { downloadLotImage } from "@/modules/aguavista/download";
import { computeFinancing } from "@/modules/aguavista/financing";
import { LOT_COLOR, MasterPlan } from "@/modules/aguavista/master-plan";

/** Module `aguavista` (Solari only): master plan with each lot's status and leads. */
export default function AguavistaPage() {
  return (
    <ModuleGate module="aguavista">
      <Suspense fallback={<Spinner />}>
        <Aguavista />
      </Suspense>
    </ModuleGate>
  );
}

type Filters = { status: string; sector: string; kind: string; maxPrice: string; minArea: string };
const EMPTY: Filters = { status: "", sector: "", kind: "", maxPrice: "", minArea: "" };

function Aguavista() {
  const plan = useAguavistaPlan();
  const lots = useAguavistaLots();
  const router = useRouter();
  const pathname = usePathname();
  const selected = useSearchParams().get("lote");
  // A lot tapped on the plan (not one arriving in the link) brings its record into view on
  // narrow screens, where it sits below the plan.
  const tapped = useRef(false);
  const select = (id: string | null) => {
    tapped.current = !!id;
    router.replace(id ? `${pathname}?lote=${id}` : pathname, { scroll: false });
  };
  const planRef = useRef<HTMLElement>(null);
  const [f, setF] = useState<Filters>(EMPTY);

  const all = useMemo(() => lots.data ?? [], [lots.data]);
  const matches = (l: AguavistaLot) =>
    (!f.status || l.status === f.status) &&
    (!f.sector || l.sector === f.sector) &&
    (!f.kind || l.kind === f.kind) &&
    (!f.maxPrice || (l.price !== null && l.price <= Number(f.maxPrice))) &&
    (!f.minArea || (l.area_m2 ?? 0) >= Number(f.minArea));
  const dimmed = all.filter((l) => !matches(l)).map((l) => l.unit_id);
  const count = (s: UnitStatus) => all.filter((l) => l.status === s).length;
  const lot = all.find((l) => l.unit_id === selected);

  if (plan.error || lots.error) return <ErrorBox>{errorText(plan.error ?? lots.error)}</ErrorBox>;
  if (!plan.data || !lots.data) return <Spinner />;
  const sectors = plan.data.sectors;

  return (
    <div className="space-y-4">
      <PageHeader
        crumbs={[{ label: "Catálogo", href: "/catalogo" }, { label: "Aguavista", href: `/catalogo/${plan.data.development_id}` }, { label: "Master plan" }]}
        title="Aguavista · Master plan"
        subtitle={
          <span className="flex flex-wrap gap-3">
            {(["disponible", "reservado", "vendido"] as const).map((s) => (
              <span key={s} className="flex items-center gap-1.5">
                <span aria-hidden className="size-2.5 rounded-full" style={{ background: LOT_COLOR[s] }} />
                <strong className="font-medium text-text">{count(s)}</strong> {UNIT_STATUS_LABEL[s].toLowerCase()}s
              </span>
            ))}
          </span>
        }
      />

      <div className="grid grid-cols-2 gap-2 sm:flex sm:flex-wrap">
        <Select aria-label="Estado" className="w-full sm:w-auto" value={f.status} onChange={(e) => setF({ ...f, status: e.target.value })}>
          <option value="">Estado: todos</option>
          {Object.entries(UNIT_STATUS_LABEL).map(([k, v]) => (
            <option key={k} value={k}>
              {v}
            </option>
          ))}
        </Select>
        <Select aria-label="Sector" className="w-full sm:w-auto" value={f.sector} onChange={(e) => setF({ ...f, sector: e.target.value })}>
          <option value="">Sector: todos</option>
          {sectors.map((s) => (
            <option key={s.key} value={s.key}>
              {s.label}
            </option>
          ))}
        </Select>
        <Select aria-label="Tipo" className="w-full sm:w-auto" value={f.kind} onChange={(e) => setF({ ...f, kind: e.target.value })}>
          <option value="">Lotes y casas</option>
          <option value="lote">Solo lotes</option>
          <option value="casa">Solo casas</option>
        </Select>
        <Input aria-label="Precio máximo" className="w-full sm:w-40" type="number" inputMode="numeric" placeholder="Precio máx. USD" value={f.maxPrice} onChange={(e) => setF({ ...f, maxPrice: e.target.value })} />
        <Input aria-label="Superficie mínima" className="w-full sm:w-40" type="number" inputMode="numeric" placeholder="Superficie mín. m²" value={f.minArea} onChange={(e) => setF({ ...f, minArea: e.target.value })} />
        {JSON.stringify(f) !== JSON.stringify(EMPTY) && (
          <Button variant="ghost" onClick={() => setF(EMPTY)}>
            Limpiar
          </Button>
        )}
      </div>

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-[minmax(0,1fr)_360px]">
        <Card ref={planRef} className="h-[60dvh] min-h-[340px] scroll-mt-16 overflow-hidden md:h-[68vh] md:min-h-[420px]">
          <MasterPlan imageUrl={plan.data.image_url} width={plan.data.image_width} height={plan.data.image_height} lots={all} dimmed={dimmed} selected={selected} onSelect={select} className="h-full" />
        </Card>
        <div className="space-y-3">
          {lot ? (
            <LotPanel
              key={lot.unit_id}
              lot={lot}
              plan={plan.data}
              reveal={tapped.current}
              onClose={() => select(null)}
              onBackToPlan={() => planRef.current?.scrollIntoView({ behavior: "smooth", block: "start" })}
            />
          ) : (
            <div className="anim-fade rounded-card border-2 border-dashed border-control p-6 text-center text-muted">Tocá un lote del plano para ver su ficha, sus leads, cambiar el estado y simular la financiación.</div>
          )}
          <p className="text-small text-faint">
            Borde punteado: ubicación aproximada en el plano. <span className="pointer-coarse:hidden">Ruedita o botones para hacer zoom; arrastrá para moverte.</span>
            <span className="hidden pointer-coarse:inline">Pellizcá o usá los botones para hacer zoom; deslizá un dedo para moverte.</span>
          </p>
        </div>
      </div>
    </div>
  );
}

function LotPanel({ lot, plan, reveal, onClose, onBackToPlan }: { lot: AguavistaLot; plan: AguavistaPlan; reveal: boolean; onClose: () => void; onBackToPlan: () => void }) {
  const ref = useRef<HTMLElement>(null);
  useEffect(() => {
    // Below the plan (single column): show the record that was just tapped.
    if (reveal && !window.matchMedia("(min-width: 1280px)").matches) ref.current?.scrollIntoView({ behavior: "smooth", block: "start" });
  }, [reveal]);
  const update = useUpdateAguavistaLot();
  const brand = useMe().data?.organization.branding;
  const leads = useLeads({ unit_id: lot.unit_id });
  const stages = useStages();
  const [error, setError] = useState<string | null>(null);
  const stageById = new Map((stages.data ?? []).map((s) => [s.id, s]));
  const name = `${lot.kind === "lote" ? "Lote" : "Casa"} ${lot.number} · Mz ${lot.block}`;
  const sector = plan.sectors.find((s) => s.key === lot.sector)?.label ?? lot.sector;

  return (
    <Card ref={ref} className="anim-slide scroll-mt-16 overflow-hidden">
      {lot.cover_url && (
        <div className="overflow-hidden">
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img src={lot.cover_url} alt="" className="anim-ken aspect-[16/9] w-full object-cover" />
        </div>
      )}
      <div className="space-y-4 p-4">
        <div className="flex items-start justify-between gap-2">
          <div>
            <h2 className="text-section font-semibold">{name}</h2>
            <p className="text-small text-muted">Sector {sector}</p>
          </div>
          <div className="flex items-center gap-2">
            <span key={lot.status} className="anim-pop">
              <UnitStatusPill status={lot.status} />
            </span>
            <button type="button" aria-label="Cerrar ficha" onClick={onClose} className="grid size-9 place-items-center rounded-control text-lg text-muted hover:bg-active xl:size-auto xl:px-1.5 xl:text-base">
              ×
            </button>
          </div>
        </div>

        <Facts
          items={[
            ["Superficie", lot.area_m2 ? `${lot.area_m2} m²` : "—"],
            ["Frente", lot.front_m ? `${lot.front_m} m` : "—"],
            ["Precio", <strong key="p" className="tabular text-section">{money(lot.price, lot.currency)}</strong>],
          ]}
        />

        {lot.features.length > 0 && (
          <ul className="flex flex-wrap gap-1">
            {lot.features.map((c) => (
              <li key={c}>
                <Pill>{c}</Pill>
              </li>
            ))}
          </ul>
        )}

        <label className="block">
          <span className="text-small font-medium text-muted">Estado</span>
          <Select
            className="mt-1 w-full"
            value={lot.status}
            disabled={update.isPending}
            onChange={(e) => {
              setError(null);
              update.mutate({ unitId: lot.unit_id, status: e.target.value as UnitStatus }, { onError: (err) => setError(errorText(err)) });
            }}
          >
            {Object.entries(UNIT_STATUS_LABEL).map(([k, v]) => (
              <option key={k} value={k}>
                {v}
              </option>
            ))}
          </Select>
        </label>
        {error && <ErrorBox>{error}</ErrorBox>}
        {lot.last_status_change && (
          <p className="-mt-2 text-small text-faint">
            Último cambio: {UNIT_STATUS_LABEL[lot.last_status_change.from_status].toLowerCase()} → {UNIT_STATUS_LABEL[lot.last_status_change.to_status].toLowerCase()}
            {lot.last_status_change.by ? `, por ${lot.last_status_change.by.name}` : ""} · {ago(lot.last_status_change.at)}
          </p>
        )}

        <div>
          <p className="mb-1.5 text-small font-medium text-muted">Leads ({leads.data?.length ?? "…"})</p>
          {leads.data && leads.data.length === 0 && <p className="text-small text-faint">Nadie consultó por este lote todavía.</p>}
          <ul className="space-y-1">
            {leads.data?.map((l, i) => (
              <li key={l.id} className="anim-rise" style={{ ["--i" as string]: i + 2 }}>
                <Link href={`/leads/${l.id}`} className="flex items-center justify-between gap-2 rounded-control px-2 py-1.5 transition-colors duration-150 hover:bg-raised">
                  <span className="min-w-0">
                    <span className="block truncate text-[13.5px] font-medium">{l.client.name}</span>
                    <span className="text-small text-muted">
                      {l.assigned_agent?.name ?? "Sin asignar"} · {ago(l.updated_at)}
                    </span>
                  </span>
                  <StagePill stage={stageById.get(l.stage_id)} />
                </Link>
              </li>
            ))}
          </ul>
        </div>

        {lot.price !== null && <Financing price={lot.price} plan={plan} currency={lot.currency} />}

        <div className="flex flex-wrap gap-2">
          <Button variant="ghost" className="xl:hidden" onClick={onBackToPlan}>
            Volver al plano
          </Button>
          <Button onClick={() => downloadLotImage({ imageUrl: plan.image_url, width: plan.image_width, height: plan.image_height, lot, title: `Aguavista · ${name}`, logo: brand?.logo_url ? { url: brand.logo_url, onDark: false } : brand?.logo_on_dark_url ? { url: brand.logo_on_dark_url, onDark: true } : null })}>Descargar plano para WhatsApp</Button>
          <Link href={`/catalogo/unidad/${lot.unit_id}`} className="inline-flex h-[var(--control-height)] items-center text-[13.5px] text-brand-accent hover:underline">
            Ver unidad
          </Link>
        </div>
      </div>
    </Card>
  );
}

function Financing({ price, plan, currency }: { price: number; plan: AguavistaPlan; currency: string }) {
  return (
    <div className="space-y-2.5 rounded-control bg-raised p-3">
      <p className="text-small font-semibold">Simulador de financiación</p>
      {plan.financing_plans.map((p, i) => (
        <PlanRow key={p.id} index={i} name={p.name} installments={p.installments} result={computeFinancing(price, p)} currency={currency} />
      ))}
    </div>
  );
}

/** One plan; its figures count up when the lot changes, so the difference reads as change. */
function PlanRow({ index, name, installments, result, currency }: { index: number; name: string; installments: number; result: ReturnType<typeof computeFinancing>; currency: string }) {
  const total = useCountUp(result.total, 750, true);
  const down = useCountUp(result.down_payment, 750, true);
  const fee = useCountUp(result.installment, 750, true);
  return (
    <div className="anim-rise text-[13px]" style={{ ["--i" as string]: index + 4 }}>
      <p className="text-muted">{name}</p>
      <p className="tabular font-semibold">
        {installments === 0 ? `${money(Math.round(total), currency)} al contado` : `${money(Math.round(down), currency)} + ${installments} cuotas de ${money(Math.round(fee), currency)}`}
      </p>
    </div>
  );
}
