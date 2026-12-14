import { DEMO_AUTH, supabase } from "@/lib/auth/supabase";

/**
 * Profile photos (contract: updateMe). The photo goes to the private Storage bucket `avatars`, at
 * one fixed path per person, and the API keeps only that path (`avatar_path`). To show photos the
 * front signs their URLs with the user's own session, in one batch: if the API signed them, every
 * list (leads, history, agents) would make an extra call to Storage.
 *
 * Without a Supabase project (the demo), the same functions keep the photo in the mock's db.
 */

export const AVATAR_TYPES = ["image/jpeg", "image/png", "image/webp"];
export const MAX_AVATAR_BYTES = 2 * 1024 * 1024; // the bucket's own limit: Storage rejects more
const SIGNED_URL_SECONDS = 60 * 60;

/** The only path a user may use: the same rule as Storage's policies and the API. */
export const avatarPath = (orgId: string, userId: string) => `${orgId}/${userId}/avatar`;

/** What is wrong with the file, in Spanish, before trying to upload it (Storage checks it again). */
export function avatarProblem(file: Pick<File, "type" | "size">): string | null {
  if (!AVATAR_TYPES.includes(file.type)) return "La foto tiene que ser JPG, PNG o WebP.";
  if (file.size > MAX_AVATAR_BYTES) return "La foto puede pesar hasta 2 MB.";
  return null;
}

export class AvatarError extends Error {}

/** Uploads (or replaces) the user's photo and returns the path to save with `PATCH /me`. */
export async function uploadAvatar(orgId: string, userId: string, file: File): Promise<string> {
  const problem = avatarProblem(file);
  if (problem) throw new AvatarError(problem);
  const path = avatarPath(orgId, userId);
  if (DEMO_AUTH) {
    const { db, save } = await import("@/mocks/db");
    (db().avatars ??= {})[path] = await dataUrl(file);
    save();
    return path;
  }
  const { error } = await supabase().storage.from("avatars").upload(path, file, { upsert: true, contentType: file.type });
  if (error) throw new AvatarError(uploadErrorText(error.message));
  return path;
}

/** Deletes the user's photo file (after `PATCH /me` with `avatar_path: null`). */
export async function removeAvatar(orgId: string, userId: string): Promise<void> {
  const path = avatarPath(orgId, userId);
  if (DEMO_AUTH) {
    const { db, save } = await import("@/mocks/db");
    delete db().avatars?.[path];
    save();
    return;
  }
  const { error } = await supabase().storage.from("avatars").remove([path]);
  if (error) throw new AvatarError("No pudimos borrar la foto. Probá de nuevo.");
}

/**
 * URLs to show a batch of photos (one call for the whole list), by path. A photo that cannot be
 * signed (deleted meanwhile, another organization) is left out: show the initials instead. A failed
 * call throws.
 */
export async function signAvatarUrls(paths: Array<string | null | undefined>): Promise<Record<string, string>> {
  const wanted = [...new Set(paths.filter((p): p is string => !!p))];
  if (!wanted.length) return {};
  if (DEMO_AUTH) {
    const { db } = await import("@/mocks/db");
    const stored = db().avatars ?? {};
    return Object.fromEntries(wanted.filter((p) => stored[p]).map((p) => [p, stored[p]]));
  }
  const { data, error } = await supabase().storage.from("avatars").createSignedUrls(wanted, SIGNED_URL_SECONDS);
  // A failed call is not "no photo": throw so the caller can retry instead of caching initials.
  if (error || !data) throw new AvatarError("No pudimos cargar las fotos.");
  return Object.fromEntries(data.flatMap((d) => (d.path && d.signedUrl && !d.error ? [[d.path, d.signedUrl] as const] : [])));
}

/** Storage's own rejections (size, type), in Spanish; anything else is a generic retry. */
function uploadErrorText(message: string): string {
  if (/exceeded the maximum allowed size|payload too large/i.test(message)) return "La foto puede pesar hasta 2 MB.";
  if (/mime type/i.test(message)) return "La foto tiene que ser JPG, PNG o WebP.";
  return "No pudimos subir la foto. Probá de nuevo.";
}

async function dataUrl(file: File): Promise<string> {
  const bytes = new Uint8Array(await file.arrayBuffer());
  let binary = "";
  for (let i = 0; i < bytes.length; i += 0x8000) binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return `data:${file.type};base64,${btoa(binary)}`;
}
