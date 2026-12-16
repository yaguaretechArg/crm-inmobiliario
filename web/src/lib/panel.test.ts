import { describe, expect, it } from "vitest";

import type { Lead, Stage } from "@/lib/api/types";
import { CHANNEL_LABEL } from "@/lib/format";
import { countByAgent, countByChannel, countByStage, periodRange, staleLeads, toZonedIso } from "./panel";

const stages: Stage[] = [
  { id: "s2", name: "Visita", position: 1, kind: "open" },
  { id: "s1", name: "Nuevo", position: 0, kind: "open" },
  { id: "s3", name: "Cerrado", position: 2, kind: "won" },
];
const stageById = new Map(stages.map((s) => [s.id, s]));
const NOW = Date.parse("2026-12-15T12:00:00Z");
const day = 86_400_000;
const iso = (daysAgo: number) => new Date(NOW - daysAgo * day).toISOString();

const lead = (id: string, over: Partial<Lead> = {}): Lead =>
  ({
    id,
    client: { id: `c${id}`, name: `Cliente ${id}`, phone: "1" },
    property: null,
    channel: "whatsapp",
    operation: "venta",
    stage_id: "s1",
    assigned_agent: { id: "a1", name: "Ana", role: "agent", avatar_path: null },
    created_via: "formulario",
    created_at: iso(30),
    updated_at: iso(1),
    last_interaction_at: iso(1),
    lost_reason: null,
    ...over,
  }) as Lead;

describe("contadores", () => {
  const leads = [lead("1"), lead("2", { stage_id: "s2", channel: "web" }), lead("3", { assigned_agent: null }), lead("4", { assigned_agent: { id: "a2", name: "Beto", role: "agent", avatar_path: null } })];

  it("por etapa, en el orden del embudo y con las etapas vacías", () => {
    expect(countByStage(leads, stages).map((r) => [r.label, r.count])).toEqual([
      ["Nuevo", 3],
      ["Visita", 1],
      ["Cerrado", 0],
    ]);
  });

  it("por asesor, con 'Sin asignar' aparte y el total igual al de la lista", () => {
    const rows = countByAgent(leads);
    expect(rows.find((r) => r.key === "none")?.label).toBe("Sin asignar");
    expect(rows.reduce((t, r) => t + r.count, 0)).toBe(leads.length);
    expect(rows[0]).toMatchObject({ label: "Ana", count: 2 });
  });

  it("por canal", () => {
    expect(countByChannel(leads, CHANNEL_LABEL).map((r) => [r.label, r.count])).toEqual([
      ["WhatsApp", 3],
      ["Web", 1],
    ]);
  });
});

describe("staleLeads", () => {
  const leads = [lead("1", { last_interaction_at: iso(2) }), lead("2", { last_interaction_at: iso(10) }), lead("3", { last_interaction_at: null, created_at: iso(20) }), lead("4", { stage_id: "s3", last_interaction_at: iso(40) })];

  it("usa 7 días por defecto, ordena por espera y deja afuera los cerrados", () => {
    expect(staleLeads(leads, stageById, undefined, NOW).map((l) => l.id)).toEqual(["3", "2"]);
  });

  it("respeta el umbral elegido", () => {
    expect(staleLeads(leads, stageById, 14, NOW).map((l) => l.id)).toEqual(["3"]);
    expect(staleLeads(leads, stageById, 1, NOW).map((l) => l.id)).toEqual(["3", "2", "1"]);
  });
});

describe("periodRange", () => {
  const now = new Date(2026, 11, 15, 15, 30);

  it("arma el offset de la zona del navegador", () => {
    expect(toZonedIso(new Date(2026, 11, 1))).toMatch(/^2026-12-01T00:00:00[+-]\d{2}:\d{2}$/);
  });

  it("todo no filtra", () => {
    expect(periodRange("todo", now)).toEqual({});
  });

  it("hoy va de la medianoche a la siguiente", () => {
    const r = periodRange("hoy", now);
    expect(r.created_from).toMatch(/^2026-12-15T00:00:00/);
    expect(r.created_to).toMatch(/^2026-12-16T00:00:00/);
  });

  it("este mes termina el día 1 del siguiente", () => {
    const r = periodRange("mes", now);
    expect(r.created_from).toMatch(/^2026-12-01T00:00:00/);
    expect(r.created_to).toMatch(/^2027-01-01T00:00:00/);
  });

  it("últimos 7 días incluye hoy", () => {
    expect(periodRange("7d", now).created_from).toMatch(/^2026-12-09T00:00:00/);
  });

  it("un rango incluye el último día", () => {
    const r = periodRange("rango", now, { from: "2026-12-01", to: "2026-12-03" });
    expect(r.created_from).toMatch(/^2026-12-01T00:00:00/);
    expect(r.created_to).toMatch(/^2026-12-04T00:00:00/);
  });

  it("un rango a medio completar solo pone el límite que hay", () => {
    expect(periodRange("rango", now, { from: "2026-12-01" })).toEqual({ created_from: expect.stringMatching(/^2026-12-01T/) });
  });
});
