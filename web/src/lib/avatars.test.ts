import { describe, expect, it } from "vitest";

import { AvatarError, avatarPath, avatarProblem, removeAvatar, signAvatarUrls, uploadAvatar } from "@/lib/avatars";
import type { Agent, Me } from "@/lib/api/types";
import { call } from "@/test/server";

// Tests run without a Supabase project: the demo path (photo kept in the mock db), with the same
// rules as Storage's policies and the API's PATCH /me.
const AGENT = "usr-solari-a1";
const ADMIN = "usr-solari-admin";
const png = (bytes = 1000) => new File([new Uint8Array(bytes)], "foto.png", { type: "image/png" });

async function me(user = AGENT) {
  return (await call<Me>(user, "GET", "/me")).data;
}

describe("foto de perfil", () => {
  it("rechaza antes de subir lo que Storage rechazaría, con el mensaje para la persona", async () => {
    expect(avatarProblem({ type: "application/pdf", size: 10 })).toBe("La foto tiene que ser JPG, PNG o WebP.");
    expect(avatarProblem({ type: "image/png", size: 2 * 1024 * 1024 + 1 })).toBe("La foto puede pesar hasta 2 MB.");
    expect(avatarProblem({ type: "image/webp", size: 2 * 1024 * 1024 })).toBeNull();
    const m = await me();
    await expect(uploadAvatar(m.organization.id, m.user.id, new File(["x"], "a.pdf", { type: "application/pdf" }))).rejects.toBeInstanceOf(AvatarError);
  });

  it("sube, guarda con PATCH /me y la foto viaja con el asesor; borrarla la saca", async () => {
    const m = await me();
    const path = await uploadAvatar(m.organization.id, m.user.id, png());
    expect(path).toBe(avatarPath(m.organization.id, m.user.id));
    const saved = await call<Me>(AGENT, "PATCH", "/me", { avatar_path: path });
    expect([saved.status, saved.data.user.avatar_path]).toEqual([200, path]);
    const agents = (await call<Agent[]>(ADMIN, "GET", "/agents")).data;
    expect(agents.find((a) => a.id === AGENT)?.avatar_path).toBe(path);
    // One batch for a whole list; a path without a photo is left out (show the initials).
    const urls = await signAvatarUrls([path, null, "otra/org/avatar", path]);
    expect(Object.keys(urls)).toEqual([path]);
    expect(urls[path]).toMatch(/^data:image\/png;base64,/);

    expect((await call<Me>(AGENT, "PATCH", "/me", { avatar_path: null })).data.user.avatar_path).toBeNull();
    await removeAvatar(m.organization.id, m.user.id);
    expect(await signAvatarUrls([path])).toEqual({});
  });

  it("PATCH /me valida como la API: solo la ruta propia y ya subida, y el nombre", async () => {
    const m = await me();
    const title = async (body: object) => {
      const r = await call<{ title: string; code: string }>(AGENT, "PATCH", "/me", body);
      expect([r.status, r.data.code]).toEqual([422, "invalid"]);
      return r.data.title;
    };
    expect(await title({ avatar_path: avatarPath(m.organization.id, m.user.id) })).toBe("Subí la foto antes de guardarla");
    expect(await title({ avatar_path: avatarPath(m.organization.id, ADMIN) })).toBe("Foto inválida");
    expect(await title({ name: "   " })).toBe("Completá el nombre");
    expect(await title({ name: null })).toBe("Completá el nombre");
    expect(await title({ name: "Ana\u0000" })).toBe("Nombre: tiene un carácter inválido");
    expect(await title({ name: "x".repeat(201) })).toBe("Nombre: hasta 200 caracteres");
    expect(await title({ name: 5 })).toBe("Revisá los datos enviados");
    const ok = await call<Me>(AGENT, "PATCH", "/me", { name: "  Carlos Ríos Editado  ", email: "otro@x.com" });
    expect([ok.data.user.name, ok.data.user.email]).toEqual(["Carlos Ríos Editado", m.user.email]);
  });
});
