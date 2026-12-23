"use client";

import Link from "next/link";
import { useRef, useState } from "react";

import { Button, ButtonLink, Card, CardHeader, EmptyState, ErrorBox, PageHeader, Pill, Spinner, type Tone } from "@/components/ui";
import { errorText, useImportLeads, useMe } from "@/lib/api/queries";
import type { ImportLeadRow, ImportLeadsResult, ImportRowResult } from "@/lib/api/types";
import { BASE_PATH } from "@/lib/routing/base-path";
import { MAX_ROWS_PER_REQUEST, chunk, parseCsv, pickSheet, rowsFromGrid, type Grid } from "@/lib/lead-import";

const STATUS: Record<ImportRowResult["status"], { label: string; tone: Tone }> = {
  created: { label: "Cliente y lead nuevos", tone: "ok" },
  client_existed: { label: "Lead nuevo, cliente existente", tone: "info" },
  skipped: { label: "Ya estaba cargada", tone: "warn" },
  error: { label: "Con error", tone: "bad" },
};

async function readFile(file: File): Promise<Grid> {
  const name = file.name.toLowerCase();
  if (name.endsWith(".csv")) return parseCsv(await file.text());
  if (name.endsWith(".xlsx")) {
    // Loaded on demand: only the admin who imports pays for the reader.
    const { default: readExcelFile } = await import("read-excel-file/browser");
    const grid = pickSheet(await readExcelFile(file));
    if (!grid) throw new Error("No encontramos la hoja «Leads» con los encabezados de la planilla.");
    return grid;
  }
  throw new Error("El archivo tiene que ser un Excel (.xlsx) o un CSV. Si es un .xls, guardalo como .xlsx desde Excel.");
}

type Loaded = { fileName: string; rows: ImportLeadRow[]; ignoredColumns: string[]; preview: ImportLeadsResult };

function ImportPage() {
  const me = useMe();
  const importLeads = useImportLeads();
  const input = useRef<HTMLInputElement>(null);
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const [done, setDone] = useState<ImportLeadsResult | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [reading, setReading] = useState(false);
  const [onlyProblems, setOnlyProblems] = useState(false);

  if (me.isLoading) return <Spinner />;
  if (me.data?.user.role !== "admin") {
    return (
      <div className="space-y-5">
        <PageHeader title="Importar leads" />
        <Card>
          <EmptyState title="Solo un administrador puede importar" action={<ButtonLink href="/leads">Volver a los leads</ButtonLink>}>
            Pedile a un administrador que cargue la planilla.
          </EmptyState>
        </Card>
      </div>
    );
  }

  const reset = () => {
    setLoaded(null);
    setDone(null);
    setProblem(null);
    setOnlyProblems(false);
    importLeads.reset();
    if (input.current) input.current.value = "";
  };

  const onFile = async (file: File | undefined) => {
    if (!file) return;
    reset();
    setReading(true);
    try {
      const parsed = rowsFromGrid(await readFile(file));
      if (!parsed.ok) return setProblem(parsed.error);
      if (parsed.rows.length === 0) return setProblem("La planilla no tiene filas con datos.");
      const preview = await importLeads.mutateAsync({ rows: parsed.rows, dryRun: true });
      setLoaded({ fileName: file.name, rows: parsed.rows, ignoredColumns: parsed.ignoredColumns, preview });
    } catch (e) {
      setProblem(e instanceof Error && !("problem" in e) ? e.message : errorText(e));
    } finally {
      setReading(false);
    }
  };

  const confirm = async () => {
    if (!loaded) return;
    setProblem(null);
    try {
      setDone(await importLeads.mutateAsync({ rows: loaded.rows, dryRun: false }));
    } catch (e) {
      setProblem(`${errorText(e)} Si se cortó a la mitad, volvé a subir la planilla: lo que ya entró se saltea.`);
    }
  };

  const result = done ?? loaded?.preview ?? null;
  const batches = loaded ? chunk(loaded.rows).length : 0;
  const toImport = loaded ? loaded.preview.summary.created + loaded.preview.summary.client_existed : 0;
  const byRow = new Map((loaded?.rows ?? []).map((r) => [r.row, r]));
  const shown = (result?.rows ?? []).filter((r) => !onlyProblems || r.status === "error" || r.status === "skipped");

  return (
    <div className="space-y-5">
      <PageHeader
        crumbs={[{ label: "Leads", href: "/leads" }, { label: "Importar" }]}
        title="Importar leads"
        subtitle="Subí la planilla de importación, mirá qué va a pasar con cada fila y confirmá."
      />

      {!result && (
        <Card>
          <CardHeader title="1. Elegí la planilla" subtitle="Excel (.xlsx) o CSV, con las columnas de la planilla de importación. Cada fila es una consulta." />
          <div className="space-y-3 p-4">
            <input
              ref={input}
              type="file"
              accept=".xlsx,.csv"
              aria-label="Planilla de importación"
              disabled={reading}
              onChange={(e) => onFile(e.target.files?.[0])}
              className="block w-full text-[13.5px] file:mr-3 file:h-[var(--control-height)] file:rounded-control file:border file:border-control file:bg-surface file:px-3 file:text-[13.5px] file:font-medium hover:file:bg-raised"
            />
            {reading && <Spinner label="Leyendo la planilla…" />}
            <p className="text-small">
              <a href={`${BASE_PATH}/plantillas/planilla-importacion-leads.xlsx`} download className="font-medium text-brand-text underline">
                Bajar la planilla modelo
              </a>{" "}
              <span className="text-muted">(Excel, con las columnas, los valores permitidos y una hoja que explica cada una).</span>
            </p>
            <p className="text-small text-muted">No se guarda nada hasta que confirmes. Volver a subir la misma planilla saltea lo que ya entró.</p>
          </div>
        </Card>
      )}

      {problem && <ErrorBox>{problem}</ErrorBox>}

      {result && loaded && (
        <>
          <Card>
            <CardHeader
              title={done ? "Importación terminada" : `2. Vista previa de ${loaded.fileName}`}
              subtitle={done ? "Esto es lo que se cargó." : "Todavía no se guardó nada."}
              action={
                done ? (
                  <ButtonLink href="/leads" variant="primary">
                    Ver los leads
                  </ButtonLink>
                ) : undefined
              }
            />
            <dl className="grid grid-cols-2 gap-3 p-4 md:grid-cols-5">
              {(
                [
                  ["Filas", result.summary.total, "neutral"],
                  ["Clientes y leads nuevos", result.summary.created, "ok"],
                  ["Lead nuevo, cliente existente", result.summary.client_existed, "info"],
                  ["Ya estaban cargadas", result.summary.skipped, "warn"],
                  ["Con error", result.summary.errors, "bad"],
                ] as Array<[string, number, Tone]>
              ).map(([label, n, tone]) => (
                <div key={label} className="space-y-1">
                  <dt className="text-small text-muted">{label}</dt>
                  <dd>
                    <Pill tone={n > 0 ? tone : "neutral"}>{n}</Pill>
                  </dd>
                </div>
              ))}
            </dl>
            {loaded.ignoredColumns.length > 0 && <p className="px-4 pb-4 text-small text-muted">Columnas que no se usan: {loaded.ignoredColumns.join(", ")}.</p>}
          </Card>

          {!done && batches > 1 && (
            <p className="text-small text-muted">
              La planilla tiene más de {MAX_ROWS_PER_REQUEST} filas: se manda en {batches} tandas. Si la misma consulta está repetida en tandas distintas, la vista previa no lo marca; al importar sí se saltea.
            </p>
          )}

          <Card className="overflow-x-auto">
            <CardHeader
              title="Fila por fila"
              action={
                <label className="flex items-center gap-2 text-small text-muted">
                  <input type="checkbox" checked={onlyProblems} onChange={(e) => setOnlyProblems(e.target.checked)} />
                  Solo errores y salteadas
                </label>
              }
            />
            {shown.length === 0 ? (
              <EmptyState title="Nada para mostrar">No hay filas con errores ni salteadas.</EmptyState>
            ) : (
              <table className="w-full min-w-[640px] text-left text-[13.5px]">
                <thead className="border-b border-rule text-small text-muted">
                  <tr>
                    <th className="px-4 py-2.5 font-medium">Fila</th>
                    <th className="px-3 py-2.5 font-medium">Cliente</th>
                    <th className="px-3 py-2.5 font-medium">Resultado</th>
                    <th className="px-3 py-2.5 font-medium">Detalle</th>
                  </tr>
                </thead>
                <tbody>
                  {shown.map((r) => {
                    const src = byRow.get(r.row);
                    return (
                      <tr key={r.row} className="border-b border-rule align-top last:border-0">
                        <td className="px-4 py-2.5 text-muted">{r.row}</td>
                        <td className="px-3 py-2.5">
                          <div className="font-medium">{String(src?.name ?? "—")}</div>
                          <div className="text-small text-muted">{String(src?.phone ?? "")}</div>
                        </td>
                        <td className="px-3 py-2.5">
                          <Pill tone={STATUS[r.status].tone}>{STATUS[r.status].label}</Pill>
                        </td>
                        <td className="px-3 py-2.5 text-muted">
                          {r.messages.length === 0 ? "—" : r.messages.map((m, i) => <div key={i}>{m}</div>)}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            )}
          </Card>

          <div className="flex flex-wrap items-center gap-2">
            {done ? (
              <Button onClick={reset}>Importar otra planilla</Button>
            ) : (
              <>
                <Button variant="primary" disabled={toImport === 0 || importLeads.isPending} onClick={confirm}>
                  {importLeads.isPending ? "Importando…" : toImport === 0 ? "No hay nada para importar" : `Confirmar: importar ${toImport} ${toImport === 1 ? "lead" : "leads"}`}
                </Button>
                <Button onClick={reset} disabled={importLeads.isPending}>
                  Elegir otra planilla
                </Button>
                {loaded.preview.summary.errors > 0 && <span className="text-small text-muted">Las filas con error no se importan; el resto sí.</span>}
              </>
            )}
          </div>
        </>
      )}

      {!result && !reading && (
        <p className="text-small text-muted">
          <Link href="/leads" className="underline">
            Volver a los leads
          </Link>
        </p>
      )}
    </div>
  );
}

export default ImportPage;
