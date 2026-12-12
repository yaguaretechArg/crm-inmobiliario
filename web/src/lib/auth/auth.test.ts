import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { signInErrorMessage } from "./index";

// The auth mode is read from NEXT_PUBLIC_SUPABASE_URL when the module loads, so each mode
// re-imports the modules after setting the environment (that is why the imports below are dynamic).
const signInWithOtp = vi.fn();
const signOut = vi.fn();
const getSession = vi.fn();
const signInWithPasswordMock = vi.fn();
const updateUser = vi.fn();
const reauthenticate = vi.fn();
const resetPasswordForEmail = vi.fn();
vi.mock("@supabase/supabase-js", () => ({
  createClient: vi.fn(() => ({
    auth: { signInWithOtp, signOut, getSession, signInWithPassword: signInWithPasswordMock, updateUser, reauthenticate, resetPasswordForEmail },
  })),
}));

async function loadWithSupabase() {
  vi.stubEnv("NEXT_PUBLIC_SUPABASE_URL", "https://example.supabase.co");
  vi.stubEnv("NEXT_PUBLIC_SUPABASE_ANON_KEY", "anon-key");
  vi.resetModules();
  return { auth: await import("./index"), session: await import("./session") };
}

beforeEach(() => {
  vi.stubGlobal("window", { location: { origin: "https://solari.yaguaretech.net" } });
  signInWithOtp.mockReset();
  signOut.mockReset();
  getSession.mockReset();
  signInWithPasswordMock.mockReset();
  updateUser.mockReset();
  reauthenticate.mockReset();
  resetPasswordForEmail.mockReset();
});
afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
  vi.resetModules();
});

describe("ingreso con Supabase (magic link)", () => {
  it("pide el link sin crear usuarios y con la vuelta a /auth/callback", async () => {
    signInWithOtp.mockResolvedValue({ error: null });
    const { auth } = await loadWithSupabase();
    expect(await auth.signInWithEmail("  Laura@Solari.com ")).toEqual({ kind: "link_sent" });
    expect(signInWithOtp).toHaveBeenCalledWith({
      email: "laura@solari.com",
      options: { shouldCreateUser: false, emailRedirectTo: "https://solari.yaguaretech.net/auth/callback" },
    });
  });

  it("un email que no es usuario no recibe link: «no tiene acceso»", async () => {
    signInWithOtp.mockResolvedValue({ error: { code: "otp_disabled", status: 422, message: "Signups not allowed for otp" } });
    const { auth } = await loadWithSupabase();
    expect(await auth.signInWithEmail("nadie@otra.com")).toEqual({ kind: "error", message: expect.stringContaining("no tiene acceso") });
  });

  it("sin conexión muestra un error en español, no una excepción", async () => {
    signInWithOtp.mockRejectedValue(new TypeError("Failed to fetch"));
    const { auth } = await loadWithSupabase();
    expect(await auth.signInWithEmail("laura@solari.com")).toEqual({ kind: "error", message: expect.stringContaining("conectarnos") });
  });

  it("el token de cada pedido sale de la sesión de Supabase, y salir la cierra", async () => {
    getSession.mockResolvedValue({ data: { session: { access_token: "jwt-123" } } });
    const { auth, session } = await loadWithSupabase();
    expect(await session.getAccessToken()).toBe("jwt-123");
    await auth.signOut();
    expect(signOut).toHaveBeenCalledWith({ scope: "local" });
    expect(auth.demoUsersFor("solari")).toEqual([]);
  });
});

describe("modo demo (sin Supabase)", () => {
  it("entra con el usuario de prueba y no llama a Supabase", async () => {
    vi.stubEnv("NEXT_PUBLIC_SUPABASE_URL", "");
    vi.resetModules();
    const auth = await import("./index");
    const session = await import("./session");
    expect(await auth.signInWithEmail("carlos@solari.demo")).toEqual({ kind: "signed_in" });
    expect(await session.getAccessToken()).toBe("demo:usr-solari-a1");
    expect((await auth.signInWithEmail("nadie@otra.com")).kind).toBe("error");
    await auth.signOut();
    expect(await session.getAccessToken()).toBeNull();
    expect(signInWithOtp).not.toHaveBeenCalled();
  });
});

describe("Supabase a medio configurar", () => {
  it("una URL sin anon key queda en modo demo en vez de fallar en cada pedido", async () => {
    vi.stubEnv("NEXT_PUBLIC_SUPABASE_URL", "https://example.supabase.co");
    vi.stubEnv("NEXT_PUBLIC_SUPABASE_ANON_KEY", "");
    const error = vi.spyOn(console, "error").mockImplementation(() => {});
    try {
      vi.resetModules();
      const auth = await import("./index");
      expect(auth.DEMO_AUTH).toBe(true);
      expect(await auth.signInWithEmail("carlos@solari.demo")).toEqual({ kind: "signed_in" });
      expect(error).toHaveBeenCalledWith(expect.stringContaining("NEXT_PUBLIC_SUPABASE_ANON_KEY"));
    } finally {
      error.mockRestore();
    }
  });
});

describe("signInErrorMessage", () => {
  it("traduce los errores de Supabase Auth", () => {
    expect(signInErrorMessage({ message: "Signups not allowed for otp" })).toContain("no tiene acceso");
    expect(signInErrorMessage({ code: "over_email_send_rate_limit", status: 429 })).toContain("Esperá un minuto");
    expect(signInErrorMessage({ code: "email_address_invalid" })).toBe("Revisá el email.");
    expect(signInErrorMessage({ code: "unexpected_failure", status: 500, message: "boom" })).not.toContain("boom");
  });
});

describe("contraseña", () => {
  it("revisa la contraseña nueva antes de mandarla", async () => {
    const { auth } = await loadWithSupabase();
    expect(auth.checkNewPassword("corta", "corta")).toContain("al menos 10");
    expect(auth.checkNewPassword("sololetraslargas", "sololetraslargas")).toContain("letras y números");
    expect(auth.checkNewPassword("1234567890123", "1234567890123")).toContain("letras y números");
    expect(auth.checkNewPassword("clave-larga-1", "otra-clave-larga-2")).toContain("no coinciden");
    expect(auth.checkNewPassword("clave-larga-1", "clave-larga-1")).toBeNull();
  });

  it("entra con email y contraseña, con el email normalizado", async () => {
    signInWithPasswordMock.mockResolvedValue({ error: null });
    const { auth } = await loadWithSupabase();
    expect(await auth.signInWithPassword("  Laura@Solari.com ", "una-clave-larga")).toEqual({ kind: "signed_in" });
    expect(signInWithPasswordMock).toHaveBeenCalledWith({ email: "laura@solari.com", password: "una-clave-larga" });
  });

  it("una contraseña incorrecta o un email desconocido dan el mismo mensaje", async () => {
    signInWithPasswordMock.mockResolvedValue({ error: { code: "invalid_credentials", status: 400, message: "Invalid login credentials" } });
    const { auth } = await loadWithSupabase();
    const r = await auth.signInWithPassword("laura@solari.com", "mala");
    expect(r).toEqual({ kind: "error", message: "Email o contraseña incorrectos." });
    expect(auth.passwordSignInErrorMessage({ status: 429 })).toContain("Demasiados intentos");
  });

  it("sin conexión muestra un error en español, no una excepción", async () => {
    signInWithPasswordMock.mockRejectedValue(new TypeError("Failed to fetch"));
    const { auth } = await loadWithSupabase();
    expect(await auth.signInWithPassword("laura@solari.com", "una-clave-larga")).toEqual({ kind: "error", message: expect.stringContaining("conectarnos") });
  });

  it("pide crear la contraseña solo a quien todavía no la tiene", async () => {
    const { auth } = await loadWithSupabase();
    getSession.mockResolvedValue({ data: { session: null } });
    expect(await auth.passwordState()).toBe("no_session");
    getSession.mockResolvedValue({ data: { session: { user: { user_metadata: {} } } } });
    expect(await auth.passwordState()).toBe("needed");
    getSession.mockResolvedValue({ data: { session: { user: { user_metadata: { has_password: true } } } } });
    expect(await auth.passwordState()).toBe("set");
  });

  it("guarda la contraseña y deja marcado que ya la tiene", async () => {
    updateUser.mockResolvedValue({ error: null });
    const { auth } = await loadWithSupabase();
    expect(await auth.savePassword("una-clave-larga")).toEqual({ ok: true });
    expect(updateUser).toHaveBeenCalledWith({ password: "una-clave-larga", data: { has_password: true } });
  });

  it("pide un código por mail cuando la sesión es vieja y lo manda como nonce", async () => {
    updateUser.mockResolvedValueOnce({ error: { code: "reauthentication_needed", status: 400 } });
    const { auth } = await loadWithSupabase();
    expect(await auth.savePassword("clave-larga-1")).toEqual({ ok: false, needsCode: true, message: expect.stringContaining("código") });
    reauthenticate.mockResolvedValue({ error: null });
    expect(await auth.sendPasswordCode()).toEqual({ ok: true });
    updateUser.mockResolvedValueOnce({ error: null });
    expect(await auth.savePassword("clave-larga-1", " 123456 ")).toEqual({ ok: true });
    expect(updateUser).toHaveBeenLastCalledWith({ password: "clave-larga-1", data: { has_password: true }, nonce: "123456" });
    updateUser.mockResolvedValueOnce({ error: { code: "reauthentication_not_valid", status: 422 } });
    expect(await auth.savePassword("clave-larga-1", "000000")).toMatchObject({ ok: false, needsCode: true });
  });

  it("traduce los errores al guardar", async () => {
    updateUser.mockResolvedValue({ error: { code: "weak_password", status: 422 } });
    const { auth } = await loadWithSupabase();
    expect(await auth.savePassword("12345678")).toEqual({ ok: false, message: expect.stringContaining("fácil de adivinar") });
    expect(auth.savePasswordErrorMessage({ code: "same_password" })).toContain("distinta");
    expect(auth.savePasswordErrorMessage({ status: 401 })).toContain("sesión venció");
  });

  it("el pedido de restablecer responde igual exista o no el email, y vuelve a /restablecer-contrasena", async () => {
    const { auth } = await loadWithSupabase();
    resetPasswordForEmail.mockResolvedValue({ error: null });
    expect(await auth.requestPasswordReset("Laura@Solari.com")).toEqual({ ok: true });
    expect(resetPasswordForEmail).toHaveBeenCalledWith("laura@solari.com", { redirectTo: "https://solari.yaguaretech.net/restablecer-contrasena" });
    resetPasswordForEmail.mockResolvedValue({ error: { code: "user_not_found", status: 400 } });
    expect(await auth.requestPasswordReset("nadie@otra.com")).toEqual({ ok: true });
    resetPasswordForEmail.mockResolvedValue({ error: { code: "over_email_send_rate_limit", status: 429 } });
    expect(await auth.requestPasswordReset("laura@solari.com")).toEqual({ ok: false, message: expect.stringContaining("varios mails") });
  });

  it("en modo demo entra por el email y no pide ni guarda nada en Supabase", async () => {
    vi.stubEnv("NEXT_PUBLIC_SUPABASE_URL", "");
    vi.resetModules();
    const auth = await import("./index");
    expect(await auth.signInWithPassword("carlos@solari.demo", "lo-que-sea")).toEqual({ kind: "signed_in" });
    expect((await auth.signInWithPassword("nadie@otra.com", "x")).kind).toBe("error");
    expect(await auth.passwordState()).toBe("demo");
    expect(await auth.savePassword("una-clave-larga")).toEqual({ ok: true });
    expect(await auth.requestPasswordReset("carlos@solari.demo")).toEqual({ ok: true });
    expect(updateUser).not.toHaveBeenCalled();
    expect(resetPasswordForEmail).not.toHaveBeenCalled();
  });
});
