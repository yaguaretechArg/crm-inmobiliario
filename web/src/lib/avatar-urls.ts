"use client";

import { useQuery } from "@tanstack/react-query";

import { signAvatarUrls } from "@/lib/avatars";

/**
 * Signed URL of one photo. Every avatar on screen asks for its own path, but the asks of the same
 * moment go to Storage as ONE batch call (a list of 50 leads is one signing, not 50).
 */
const SIGNED_STALE_MS = 50 * 60_000; // URLs live 60 min (lib/avatars.ts)

let queue = new Map<string, Array<(url: string | null) => void>>();

export function signBatched(path: string): Promise<string | null> {
  return new Promise((resolve) => {
    const first = queue.size === 0;
    queue.set(path, [...(queue.get(path) ?? []), resolve]);
    if (!first) return;
    queueMicrotask(() => setTimeout(flush, 0));
  });
}

async function flush() {
  const batch = queue;
  queue = new Map();
  let urls: Record<string, string> = {};
  try {
    urls = await signAvatarUrls([...batch.keys()]);
  } catch {
    // Photos are decoration: without a URL the initials stay.
  }
  for (const [path, waiting] of batch) for (const done of waiting) done(urls[path] ?? null);
}

export const useAvatarUrl = (path: string | null | undefined) =>
  useQuery({
    queryKey: ["avatar", path],
    queryFn: () => signBatched(path!),
    enabled: !!path,
    staleTime: SIGNED_STALE_MS,
    gcTime: SIGNED_STALE_MS,
    retry: false,
  }).data ?? null;
