import { describe, expect, it } from "vitest";

import { keepPendingInteraction, takePendingInteraction } from "./pending-interaction";

const fakeStore = () => {
  const m = new Map<string, string>();
  return { getItem: (k: string) => m.get(k) ?? null, setItem: (k: string, v: string) => void m.set(k, v), removeItem: (k: string) => void m.delete(k) };
};

describe("resumen pendiente", () => {
  it("se guarda para la ficha del lead y se lee una sola vez", () => {
    const s = fakeStore();
    keepPendingInteraction("lead-1", { type_id: "t1", body: "Quiere visitar el lote" }, s);
    expect(takePendingInteraction("lead-2", s)).toBeNull();
    expect(takePendingInteraction("lead-1", s)).toEqual({ type_id: "t1", body: "Quiere visitar el lote" });
    expect(takePendingInteraction("lead-1", s)).toBeNull();
  });

  it("ignora un contenido roto", () => {
    const s = fakeStore();
    s.setItem("pending-interaction:lead-1", "{no es json");
    expect(takePendingInteraction("lead-1", s)).toBeNull();
    s.setItem("pending-interaction:lead-1", JSON.stringify({ type_id: 3 }));
    expect(takePendingInteraction("lead-1", s)).toBeNull();
  });
});
