import { USERS } from "@/mocks/seed";
import { BASE_PATH } from "@/lib/routing/base-path";

import { clearSession, setDemoToken } from "./session";
import { DEMO_AUTH, supabase } from "./supabase";

export { DEMO_AUTH };

/**
 * Sign-in adapter.
 * - With Supabase: magic link. Only invited users get one (sign-ups are closed: users are
 *   created by Yaguaretech's onboarding, see supabase/README.md), so an unknown email gets
 *   "no tiene acceso" instead of a new, organization-less account. The link comes back to
 *   /auth/callback, which opens the session.
 * - Demo mode: the email signs in directly as the matching demo user.
 */
export type SignInResult = { kind: "signed_in" } | { kind: "link_sent" } | { kind: "error"; message: string };

const NO_ACCESS = "Ese email no tiene acceso. Pedíselo al admin de tu inmobiliaria.";

/** Where the magic link lands (must be in the project's allowed redirect URLs). */
export function callbackUrl(origin: string) {
  const slash = process.env.NEXT_PUBLIC_STATIC_EXPORT === "1" ? "/" : "";
  return `${origin}${BASE_PATH}/auth/callback${slash}`;
}

/** Supabase Auth errors of signInWithOtp, as a Spanish message for the user. */
export function signInErrorMessage(error: { code?: string; status?: number; message?: string }): string {
  // shouldCreateUser: false on an email that is not a user.
  if (error.code === "otp_disabled" || error.code === "signup_disabled" || /signups not allowed/i.test(error.message ?? "")) return NO_ACCESS;
  if (error.code === "over_email_send_rate_limit" || error.status === 429) return "Pediste varios links seguidos. Esperá un minuto y probá de nuevo.";
  if (error.code === "email_address_invalid") return "Revisá el email.";
  return "No pudimos mandarte el link. Probá de nuevo en un rato.";
}

export async function signInWithEmail(email: string): Promise<SignInResult> {
  const clean = email.trim().toLowerCase();
  if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(clean)) return { kind: "error", message: "Revisá el email." };
  if (DEMO_AUTH) {
    const user = USERS.find((u) => u.email === clean);
    if (!user) return { kind: "error", message: NO_ACCESS };
    setDemoToken(user.id);
    return { kind: "signed_in" };
  }
  try {
    const { error } = await supabase().auth.signInWithOtp({
      email: clean,
      options: { shouldCreateUser: false, emailRedirectTo: callbackUrl(window.location.origin) },
    });
    return error ? { kind: "error", message: signInErrorMessage(error) } : { kind: "link_sent" };
  } catch {
    return { kind: "error", message: "No pudimos conectarnos. Revisá tu conexión y probá de nuevo." };
  }
}

export function signInAsDemoUser(userId: string) {
  setDemoToken(userId);
}

/** Demo users of an organization (for the quick picker). Empty outside demo mode. */
export function demoUsersFor(orgSlug: string | null) {
  if (!DEMO_AUTH) return [];
  const orgId = orgSlug === "solari" ? "org-solari" : orgSlug === "rioclaro" ? "org-rioclaro" : null;
  return USERS.filter((u) => u.active !== false && (!orgId || u.org_id === orgId));
}

// ───────── password ─────────

/** Shortest password the screens accept. Supabase Auth enforces the project's own rules on top (config.toml). */
export const PASSWORD_MIN = 10;

/** What to tell the user about a new password before sending it, or null when it is fine. */
export function checkNewPassword(password: string, confirm: string): string | null {
  if (password.length < PASSWORD_MIN) return `La contraseña tiene que tener al menos ${PASSWORD_MIN} caracteres.`;
  if (!/[A-Za-z]/.test(password) || !/\d/.test(password)) return "La contraseña tiene que combinar letras y números.";
  if (password !== confirm) return "Las dos contraseñas no coinciden.";
  return null;
}

type AuthError = { code?: string; status?: number; message?: string };

/** Supabase Auth errors of password sign-in, as a Spanish message that does not say whether the email exists. */
export function passwordSignInErrorMessage(error: AuthError): string {
  if (error.code === "invalid_credentials" || /invalid login credentials/i.test(error.message ?? "")) return "Email o contraseña incorrectos.";
  if (error.code === "email_not_confirmed") return "Todavía no abriste el mail de invitación. Abrilo y entrá con el link.";
  if (error.status === 429 || error.code === "over_request_rate_limit") return "Demasiados intentos. Esperá un minuto y probá de nuevo.";
  return "No pudimos ingresar. Probá de nuevo en un rato.";
}

/** Supabase Auth errors when saving a password. */
export function savePasswordErrorMessage(error: AuthError): string {
  if (error.code === "weak_password") return "Esa contraseña es muy fácil de adivinar. Probá con otra más larga o con números.";
  if (error.code === "same_password") return "La contraseña nueva tiene que ser distinta de la anterior.";
  if (error.status === 429 || error.code === "over_request_rate_limit") return "Demasiados intentos. Esperá un minuto y probá de nuevo.";
  if (error.status === 401 || error.code === "session_not_found" || error.code === "not_authenticated") return "Tu sesión venció. Pedí un link nuevo para entrar.";
  return "No pudimos guardar la contraseña. Probá de nuevo.";
}

/** Where the password-reset link lands (must be in the project's allowed redirect URLs). */
export function resetUrl(origin: string) {
  const slash = process.env.NEXT_PUBLIC_STATIC_EXPORT === "1" ? "/" : "";
  return `${origin}${BASE_PATH}/restablecer-contrasena${slash}`;
}

export async function signInWithPassword(email: string, password: string): Promise<SignInResult> {
  const clean = email.trim().toLowerCase();
  if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(clean)) return { kind: "error", message: "Revisá el email." };
  if (!password) return { kind: "error", message: "Escribí tu contraseña." };
  if (DEMO_AUTH) {
    // Demo users have no password: the email is enough.
    const user = USERS.find((u) => u.email === clean);
    if (!user) return { kind: "error", message: passwordSignInErrorMessage({ code: "invalid_credentials" }) };
    setDemoToken(user.id);
    return { kind: "signed_in" };
  }
  try {
    const { error } = await supabase().auth.signInWithPassword({ email: clean, password });
    return error ? { kind: "error", message: passwordSignInErrorMessage(error) } : { kind: "signed_in" };
  } catch {
    return { kind: "error", message: "No pudimos conectarnos. Revisá tu conexión y probá de nuevo." };
  }
}

/**
 * Whether the signed-in user still has to create a password: whoever came in by the first
 * link (or an invitation) has none. The flag lives in the user's metadata, set when it is saved.
 */
export type PasswordState = "demo" | "no_session" | "needed" | "set";

export async function passwordState(): Promise<PasswordState> {
  if (DEMO_AUTH) return "demo";
  const { data } = await supabase().auth.getSession();
  if (!data.session) return "no_session";
  return data.session.user.user_metadata?.has_password === true ? "set" : "needed";
}

export type Outcome = { ok: true } | { ok: false; message: string; needsCode?: boolean };

/** Saves the password of the signed-in user (first time, after a reset, or a change) and marks it as set. */
export async function savePassword(password: string, code?: string): Promise<Outcome> {
  if (DEMO_AUTH) return { ok: true };
  try {
    const { error } = await supabase().auth.updateUser({ password, data: { has_password: true }, ...(code ? { nonce: code.trim() } : {}) });
    if (!error) return { ok: true };
    // Sessions older than a day must verify with an emailed code first (secure_password_change).
    if (error.code === "reauthentication_needed") return { ok: false, needsCode: true, message: "Para cambiar la contraseña te mandamos un código por mail." };
    if (error.code === "reauthentication_not_valid") return { ok: false, needsCode: true, message: "El código no es válido o venció. Revisalo o pedí uno nuevo." };
    return { ok: false, message: savePasswordErrorMessage(error) };
  } catch {
    return { ok: false, message: "No pudimos conectarnos. Revisá tu conexión y probá de nuevo." };
  }
}

/** Emails the signed-in user a verification code, needed to save a password on an old session. */
export async function sendPasswordCode(): Promise<Outcome> {
  if (DEMO_AUTH) return { ok: true };
  try {
    const { error } = await supabase().auth.reauthenticate();
    if (error && (error.status === 429 || error.code === "over_email_send_rate_limit")) return { ok: false, message: "Pediste varios mails seguidos. Esperá un minuto y probá de nuevo." };
    return error ? { ok: false, message: "No pudimos mandar el código. Probá de nuevo." } : { ok: true };
  } catch {
    return { ok: false, message: "No pudimos conectarnos. Revisá tu conexión y probá de nuevo." };
  }
}

/** Asks for the reset email. The answer is the same whether or not the email has access. */
export async function requestPasswordReset(email: string): Promise<Outcome> {
  const clean = email.trim().toLowerCase();
  if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(clean)) return { ok: false, message: "Revisá el email." };
  if (DEMO_AUTH) return { ok: true };
  try {
    const { error } = await supabase().auth.resetPasswordForEmail(clean, { redirectTo: resetUrl(window.location.origin) });
    if (error && (error.status === 429 || error.code === "over_email_send_rate_limit")) return { ok: false, message: "Pediste varios mails seguidos. Esperá un minuto y probá de nuevo." };
    // Any other answer (including "no such user") looks the same to the person asking.
    return { ok: true };
  } catch {
    return { ok: false, message: "No pudimos conectarnos. Revisá tu conexión y probá de nuevo." };
  }
}

export async function signOut() {
  await clearSession();
}
