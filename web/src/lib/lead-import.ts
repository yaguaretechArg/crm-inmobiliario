import type { ImportLeadRow, ImportLeadsResult, ImportRowResult } from "@/lib/api/types";

/**
 * Reads the import spreadsheet (CSV or Excel) into the rows of POST /imports/leads. The sheet is fixed:
 * its headers map to the API keys below. Nothing is converted here except what JSON cannot carry (an Excel
 * date cell becomes dd/mm/aaaa); the API validates and converts every value.
 */

export type Cell = string | number | boolean | Date | null | undefined;
export type Grid = Cell[][];

export const MAX_ROWS_PER_REQUEST = 1000;

type RowKey = Exclude<keyof ImportLeadRow, "row">;

/** Header of the sheet → key of the API, in the order of the sheet. */
export const COLUMNS: ReadonlyArray<{ header: string; key: RowKey; required?: boolean }> = [
  { header: "Nombre", key: "name", required: true },
  { header: "Teléfono", key: "phone", required: true },
  { header: "Email", key: "email" },
  { header: "Notas del cliente", key: "client_notes" },
  { header: "Operación", key: "operation" },
  { header: "Canal", key: "channel" },
  { header: "Etapa", key: "stage" },
  { header: "Motivo de pérdida", key: "lost_reason" },
  { header: "Asesor (email)", key: "agent_email" },
  { header: "Código de unidad", key: "unit_code" },
  { header: "Desarrollo", key: "development" },
  { header: "Fecha de consulta", key: "created_on" },
  { header: "Última nota", key: "note" },
  { header: "Fecha de la última nota", key: "note_on" },
];

/** Lowercase, no accents, single spaces: "  Teléfono " and "TELEFONO" are the same header. */
const norm = (v: Cell) =>
  String(v ?? "")
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .replace(/\s+/g, " ")
    .trim();

const BY_HEADER = new Map(COLUMNS.map((c) => [norm(c.header), c]));

const two = (n: number) => String(n).padStart(2, "0");
/** Excel dates come as a Date at UTC; the day the person sees is the UTC one. */
const day = (d: Date) => `${two(d.getUTCDate())}/${two(d.getUTCMonth() + 1)}/${d.getUTCFullYear()}`;

function cellValue(v: Cell): string | number | boolean | null {
  if (v === null || v === undefined) return null;
  if (v instanceof Date) return Number.isNaN(v.getTime()) ? null : day(v);
  if (typeof v === "string") return v.trim() === "" ? null : v;
  return v;
}

export type ParsedSheet =
  | { ok: true; rows: ImportLeadRow[]; ignoredColumns: string[] }
  | { ok: false; error: string };

/** Finds the header row (the first one with the phone header), maps the columns and builds the rows. */
export function rowsFromGrid(grid: Grid): ParsedSheet {
  const headerAt = grid.findIndex((r) => r.some((c) => norm(c) === norm("Teléfono")));
  if (headerAt < 0) return { ok: false, error: "No encontramos los encabezados de la planilla. Usá la planilla de importación, con la columna «Teléfono»." };

  const cols: Array<RowKey | null> = [];
  const ignored: string[] = [];
  const seen = new Set<RowKey>();
  for (const h of grid[headerAt]) {
    const col = BY_HEADER.get(norm(h));
    if (col && !seen.has(col.key)) {
      cols.push(col.key);
      seen.add(col.key);
    } else {
      cols.push(null);
      if (norm(h)) ignored.push(String(h).trim());
    }
  }
  const missing = COLUMNS.filter((c) => c.required && !seen.has(c.key)).map((c) => `«${c.header}»`);
  if (missing.length) return { ok: false, error: `Faltan columnas obligatorias: ${missing.join(", ")}. Usá la planilla de importación.` };

  const rows: ImportLeadRow[] = [];
  grid.slice(headerAt + 1).forEach((cells, i) => {
    const row: ImportLeadRow = { row: headerAt + 2 + i };
    let any = false;
    cols.forEach((key, j) => {
      if (!key) return;
      const v = cellValue(cells[j]);
      if (v !== null) any = true;
      (row as Record<string, unknown>)[key] = v;
    });
    // Rows with nothing in the known columns (the sheet's empty tail) are not leads.
    if (any) rows.push(row);
  });
  return { ok: true, rows, ignoredColumns: ignored };
}

/** CSV with a comma or semicolon (Excel in Spanish saves with «;»), quotes and a possible BOM. */
export function parseCsv(input: string): Grid {
  const text = input.replace(/^\uFEFF/, "");
  const firstLine = text.split(/\r?\n/, 1)[0] ?? "";
  const sep = (firstLine.match(/;/g)?.length ?? 0) > (firstLine.match(/,/g)?.length ?? 0) ? ";" : ",";
  const grid: Grid = [];
  let row: string[] = [];
  let field = "";
  let quoted = false;
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (quoted) {
      if (c === '"' && text[i + 1] === '"') {
        field += '"';
        i++;
      } else if (c === '"') quoted = false;
      else field += c;
    } else if (c === '"') quoted = true;
    else if (c === sep) {
      row.push(field);
      field = "";
    } else if (c === "\n" || c === "\r") {
      if (c === "\r" && text[i + 1] === "\n") i++;
      row.push(field);
      grid.push(row);
      row = [];
      field = "";
    } else field += c;
  }
  if (field !== "" || row.length) {
    row.push(field);
    grid.push(row);
  }
  return grid;
}

/** Of the sheets of an Excel file, «Leads» if it exists, otherwise the first one with the phone header. */
export function pickSheet(sheets: Array<{ sheet: string; data: Grid }>): Grid | null {
  const named = sheets.find((s) => norm(s.sheet) === "leads");
  if (named) return named.data;
  return sheets.find((s) => s.data.some((r) => r.some((c) => norm(c) === norm("Teléfono"))))?.data ?? null;
}

/** Reads the sheet out of an Excel file. The reader's own errors are in English: the person gets one in Spanish. */
export async function gridFromExcel(read: () => Promise<Array<{ sheet: string; data: Grid }>>): Promise<Grid> {
  let sheets;
  try {
    sheets = await read();
  } catch {
    throw new Error("No pudimos leer el Excel. Abrilo y guardalo de nuevo como .xlsx.");
  }
  const grid = pickSheet(sheets);
  if (!grid) throw new Error("No encontramos la hoja «Leads» con los encabezados de la planilla.");
  return grid;
}

export const chunk = <T>(items: T[], size = MAX_ROWS_PER_REQUEST): T[][] => {
  const out: T[][] = [];
  for (let i = 0; i < items.length; i += size) out.push(items.slice(i, i + size));
  return out;
};

/** Adds up the results of several requests (a sheet with more than 1000 rows goes in batches). */
export function mergeResults(parts: ImportLeadsResult[]): ImportLeadsResult {
  const summary = { total: 0, created: 0, client_existed: 0, skipped: 0, errors: 0 };
  const rows: ImportRowResult[] = [];
  for (const p of parts) {
    for (const k of Object.keys(summary) as Array<keyof typeof summary>) summary[k] += p.summary[k];
    rows.push(...p.rows);
  }
  return { dry_run: parts[0]?.dry_run ?? true, summary, rows };
}
