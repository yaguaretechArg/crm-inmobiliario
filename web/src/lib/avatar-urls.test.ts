import { describe, expect, it } from "vitest";

import { signBatched } from "@/lib/avatar-urls";
import { uploadAvatar } from "@/lib/avatars";
import type { Me } from "@/lib/api/types";
import { call } from "@/test/server";

describe("firmado de fotos en lote", () => {
  it("los pedidos del mismo momento se resuelven juntos; la ruta sin foto da null", async () => {
    const me = (await call<Me>("usr-solari-a1", "GET", "/me")).data;
    const path = await uploadAvatar(me.organization.id, me.user.id, new File([new Uint8Array(500)], "f.png", { type: "image/png" }));
    const [a, b, none] = await Promise.all([signBatched(path), signBatched(path), signBatched("otra/ruta/avatar")]);
    expect(a).toMatch(/^data:image\/png/);
    expect(b).toBe(a);
    expect(none).toBeNull();
  });
});
