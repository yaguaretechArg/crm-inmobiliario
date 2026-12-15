import { describe, expect, it } from "vitest";

import { squareCrop } from "@/lib/crop";

describe("recorte cuadrado", () => {
  it("sin zoom toma el cuadrado central de la imagen", () => {
    expect(squareCrop(400, 200, 1, 0, 0)).toEqual({ side: 200, sx: 100, sy: 0 });
    expect(squareCrop(200, 400, 1, 0, 0)).toEqual({ side: 200, sx: 0, sy: 100 });
  });
  it("con zoom achica la ventana y se puede mover sin salirse de la imagen", () => {
    expect(squareCrop(400, 400, 2, 0, 0)).toEqual({ side: 200, sx: 100, sy: 100 });
    expect(squareCrop(400, 400, 2, -1, 1)).toEqual({ side: 200, sx: 0, sy: 200 });
    expect(squareCrop(400, 400, 2, -5, 9)).toEqual({ side: 200, sx: 0, sy: 200 });
  });
  it("un zoom menor a 1 se trata como 1", () => {
    expect(squareCrop(300, 300, 0.2, 0, 0).side).toBe(300);
  });
});
