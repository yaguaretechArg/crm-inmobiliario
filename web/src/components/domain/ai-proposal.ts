import type { LeadProposal } from "@/lib/api/types";

/** Names of what the assistant could not read, as the person would say them. */
export const MISSING_LABEL: Record<LeadProposal["missing"][number], string> = {
  "client.name": "el nombre",
  "client.phone": "el teléfono",
  "lead.channel": "por dónde llegó",
  "lead.operation": "si compra o alquila",
  "lead.property": "el inmueble",
};

/** "el nombre y el teléfono", "el nombre, el teléfono y el inmueble". */
export function missingText(missing: LeadProposal["missing"]): string {
  const names = missing.map((m) => MISSING_LABEL[m]);
  if (names.length <= 1) return names[0] ?? "";
  return `${names.slice(0, -1).join(", ")} y ${names[names.length - 1]}`;
}

/** What to say when the assistant cannot be used, always ending in the way out: the form. */
export function assistantErrorText(code: string | undefined, fallback: string): string {
  if (code === "ai_limit_reached") return "Tu inmobiliaria llegó al tope de uso del asistente por ahora. Cargá la consulta con el formulario de abajo.";
  if (code === "ai_unavailable") return "El asistente no responde en este momento. Cargá la consulta con el formulario de abajo.";
  return fallback;
}
