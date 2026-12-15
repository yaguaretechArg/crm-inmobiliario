import { describe, expect, it } from "vitest";

import { navFor } from "./nav";

describe("navFor", () => {
  it("muestra Aguavista solo si la organización tiene el módulo", () => {
    expect(navFor(["aguavista"]).modules.map((n) => n.label)).toEqual(["Aguavista"]);
    expect(navFor([]).modules).toEqual([]);
  });

  it("el menú base es el mismo para todas las organizaciones", () => {
    expect(navFor([]).core.map((n) => n.label)).toEqual(["Leads", "Clientes", "Catálogo", "Panel"]);
  });
});
