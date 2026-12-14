import { describe, expect, it } from "vitest";

import { assistantErrorText, missingText } from "./ai-proposal";

describe("asistente de carga", () => {
  it("nombra lo que falta en lenguaje simple", () => {
    expect(missingText([])).toBe("");
    expect(missingText(["client.phone"])).toBe("el teléfono");
    expect(missingText(["client.name", "client.phone"])).toBe("el nombre y el teléfono");
    expect(missingText(["client.name", "lead.channel", "lead.property"])).toBe("el nombre, por dónde llegó y el inmueble");
  });

  it("ante el tope o una caída ofrece el formulario", () => {
    expect(assistantErrorText("ai_limit_reached", "x")).toContain("formulario");
    expect(assistantErrorText("ai_unavailable", "x")).toContain("formulario");
    expect(assistantErrorText(undefined, "otro mensaje")).toBe("otro mensaje");
  });
});
