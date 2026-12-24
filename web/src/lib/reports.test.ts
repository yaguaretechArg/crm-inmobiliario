import { describe, expect, it } from "vitest";

import type { DailyEmailConfig } from "@/lib/api/types";

import { configProblem } from "./reports";

const ok: DailyEmailConfig = { enabled: true, send_time: "08:00", timezone: "America/Asuncion", recipient_ids: ["u1"], stale_after_days: 3 };

describe("configProblem", () => {
  it("acepta una configuración completa y una apagada sin destinatarios", () => {
    expect(configProblem(ok)).toBeNull();
    expect(configProblem({ ...ok, enabled: false, recipient_ids: [] })).toBeNull();
  });

  it("pide al menos un destinatario para activar el mail", () => {
    expect(configProblem({ ...ok, recipient_ids: [] })).toMatch(/al menos una persona/);
  });

  it("pide una hora válida y días entre 1 y 30", () => {
    expect(configProblem({ ...ok, send_time: "" })).toMatch(/hora/);
    expect(configProblem({ ...ok, send_time: "24:00" })).toMatch(/hora/);
    for (const days of [0, 31, 2.5, Number.NaN]) expect(configProblem({ ...ok, stale_after_days: days })).toMatch(/1 a 30/);
  });
});
