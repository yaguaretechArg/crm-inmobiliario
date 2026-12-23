import readExcelFile from "read-excel-file/node";
import { describe, expect, it } from "vitest";

import type { ImportLeadsResult } from "@/lib/api/types";
import { call } from "@/test/server";

import { COLUMNS, chunk, gridFromExcel, mergeResults, parseCsv, pickSheet, rowsFromGrid } from "./lead-import";

const HEADERS = ["Nombre", "Teléfono", "Email", "Notas del cliente", "Operación", "Canal", "Etapa", "Motivo de pérdida", "Asesor (email)", "Código de unidad", "Desarrollo", "Fecha de consulta", "Última nota", "Fecha de la última nota"];

describe("planilla de importación", () => {
  it("mapea los encabezados a las claves de la API y numera las filas como la planilla", () => {
    const r = rowsFromGrid([HEADERS, ["Marcos Benítez", 981555101, "marcos@ejemplo.com", null, "compra", "whatsapp", "Contactado", "", null, "#VT2451", "AguaVista", "15/11/2026", "Pidió plano", "20/11/2026"]]);
    expect(r.ok && r.rows).toEqual([
      {
        row: 2,
        name: "Marcos Benítez",
        phone: 981555101,
        email: "marcos@ejemplo.com",
        client_notes: null,
        operation: "compra",
        channel: "whatsapp",
        stage: "Contactado",
        lost_reason: null,
        agent_email: null,
        unit_code: "#VT2451",
        development: "AguaVista",
        created_on: "15/11/2026",
        note: "Pidió plano",
        note_on: "20/11/2026",
      },
    ]);
  });

  it("no depende de mayúsculas, tildes ni del orden, y avisa de las columnas que no usa", () => {
    const r = rowsFromGrid([["TELEFONO", "nombre", "Color favorito"], ["0981 555 101", "Ana", "rojo"]]);
    expect(r).toEqual({ ok: true, rows: [{ row: 2, phone: "0981 555 101", name: "Ana" }], ignoredColumns: ["Color favorito"] });
  });

  it("salta las filas vacías pero conserva el número de fila de las que siguen; una celda de fecha sale como dd/mm/aaaa", () => {
    const r = rowsFromGrid([["Planilla"], HEADERS.slice(0, 2).concat("Fecha de consulta"), ["Ana", "111111", new Date(Date.UTC(2026, 10, 5))], [null, " ", ""], ["Luis", "222222", null]]);
    expect(r.ok && r.rows.map((x) => [x.row, x.name, x.created_on])).toEqual([
      [3, "Ana", "05/11/2026"],
      [5, "Luis", null],
    ]);
  });

  it("sin encabezados o sin una columna obligatoria no manda nada", () => {
    expect(rowsFromGrid([["a", "b"]]).ok).toBe(false);
    const r = rowsFromGrid([["Teléfono", "Email"], ["1", "x"]]);
    expect(!r.ok && r.error).toContain("«Nombre»");
  });

  it("lee CSV con coma o con punto y coma, comillas y BOM", () => {
    expect(parseCsv('\uFEFFNombre,Teléfono\r\n"Pérez, Ana","0981 1"\n"Dijo ""hola""",2\n')).toEqual([["Nombre", "Teléfono"], ["Pérez, Ana", "0981 1"], ['Dijo "hola"', "2"]]);
    expect(parseCsv("Nombre;Teléfono\nAna;111111")).toEqual([["Nombre", "Teléfono"], ["Ana", "111111"]]);
  });

  it("de un Excel toma la hoja «Leads», o la primera con los encabezados", () => {
    const leads = [["Nombre", "Teléfono"]];
    expect(pickSheet([{ sheet: "Columnas", data: [["x"]] }, { sheet: "Leads", data: leads }])).toBe(leads);
    expect(pickSheet([{ sheet: "Otra", data: leads }])).toBe(leads);
    expect(pickSheet([{ sheet: "Otra", data: [["x"]] }])).toBeNull();
  });

  it("parte en tandas de 1000 y suma los resultados", () => {
    expect(chunk(Array.from({ length: 2500 }, (_, i) => i)).map((c) => c.length)).toEqual([1000, 1000, 500]);
    const part = (n: number): ImportLeadsResult => ({ dry_run: true, summary: { total: n, created: n, client_existed: 0, skipped: 0, errors: 0 }, rows: [{ row: n, status: "created", messages: [], client_id: null, lead_id: null }] });
    const m = mergeResults([part(2), part(3)]);
    expect(m.summary).toEqual({ total: 5, created: 5, client_existed: 0, skipped: 0, errors: 0 });
    expect(m.rows).toHaveLength(2);
  });

  it("las filas armadas desde la planilla las acepta la API simulada (vista previa y después importar)", async () => {
    const parsed = rowsFromGrid(parseCsv(`${HEADERS.join(";")}\nAna Prueba;0981 777 001;;;compra;whatsapp;Nuevo;;;;;01/12/2026;;\n;;;;;;;;;;;;;\nSin teléfono;;;;;;;;;;;;;`));
    if (!parsed.ok) throw new Error(parsed.error);
    expect(parsed.rows.map((r) => r.row)).toEqual([2, 4]);
    const dry = await call<ImportLeadsResult>("usr-solari-admin", "POST", "/imports/leads", { dry_run: true, rows: parsed.rows });
    expect(dry.status).toBe(200);
    expect(dry.data.rows.map((r) => [r.row, r.status])).toEqual([[2, "created"], [4, "error"]]);
    const real = await call<ImportLeadsResult>("usr-solari-admin", "POST", "/imports/leads", { dry_run: false, rows: parsed.rows });
    expect(real.data.summary).toMatchObject({ created: 1, errors: 1 });
    expect((await call("usr-solari-a1", "POST", "/imports/leads", { dry_run: true, rows: parsed.rows })).status).toBe(403);
  });

  it("la planilla modelo para bajar tiene los mismos encabezados que lee el importador y ninguna fila cargada", async () => {
    const grid = pickSheet(await readExcelFile("public/plantillas/planilla-importacion-leads.xlsx"));
    expect(grid?.[0]).toEqual(COLUMNS.map((c) => c.header));
    expect(rowsFromGrid(grid!)).toEqual({ ok: true, rows: [], ignoredColumns: [] });
  });

  it("un archivo que no es un Excel válido da un aviso en español, no el error de la librería", async () => {
    const msg = "No pudimos leer el Excel. Abrilo y guardalo de nuevo como .xlsx.";
    for (const bytes of [Buffer.from("esto no es un xlsx"), Buffer.alloc(0)]) {
      await expect(gridFromExcel(() => readExcelFile(bytes))).rejects.toThrow(msg);
    }
    await expect(gridFromExcel(async () => [{ sheet: "Otra", data: [["x"]] }])).rejects.toThrow("hoja «Leads»");
  });
});
