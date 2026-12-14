/**
 * A summary the person reviewed on «Nuevo lead» but that could not be saved with the lead (a network
 * cut, a slow request). It travels to the lead's page in sessionStorage so it can be logged there
 * instead of being lost.
 */
export type PendingInteraction = { type_id: string; body: string };

type Store = Pick<Storage, "getItem" | "setItem" | "removeItem">;

const key = (leadId: string) => `pending-interaction:${leadId}`;
const browserStore = (): Store | null => (typeof window === "undefined" ? null : window.sessionStorage);

export function keepPendingInteraction(leadId: string, draft: PendingInteraction, store: Store | null = browserStore()) {
  try {
    store?.setItem(key(leadId), JSON.stringify(draft));
  } catch {
    // Storage full or blocked: the warning on the lead page still tells the person to write it again.
  }
}

/** Reads the draft and forgets it, so it shows once. */
export function takePendingInteraction(leadId: string, store: Store | null = browserStore()): PendingInteraction | null {
  if (!store) return null;
  try {
    const raw = store.getItem(key(leadId));
    if (!raw) return null;
    store.removeItem(key(leadId));
    const d = JSON.parse(raw) as Partial<PendingInteraction>;
    return typeof d.type_id === "string" && typeof d.body === "string" ? { type_id: d.type_id, body: d.body } : null;
  } catch {
    return null;
  }
}
