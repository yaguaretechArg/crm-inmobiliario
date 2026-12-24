import type { DailyEmailConfig } from "@/lib/api/types";

/** What the form can say is wrong before asking the server (the API checks the same). */
export function configProblem(c: DailyEmailConfig): string | null {
  if (!/^([01][0-9]|2[0-3]):[0-5][0-9]$/.test(c.send_time)) return "Elegí la hora a la que querés recibir el mail.";
  if (!Number.isInteger(c.stale_after_days) || c.stale_after_days < 1 || c.stale_after_days > 30) return "Los días sin contacto van de 1 a 30.";
  if (c.enabled && c.recipient_ids.length === 0) return "Elegí al menos una persona para activar el mail.";
  return null;
}
