import { describe, expect, it } from "vitest";

import type { ClientSummary, DailyEmailConfig, DailySummary, ImportLeadsResult, Lead, LeadProposal, Me, Stage } from "@/lib/api/types";
import { db } from "@/mocks/db";
import { call, callWithToken, fakeJwt } from "@/test/server";

/**
 * Executable spec of the API rules (multi-tenant, modules, permissions).
 * The FastAPI backend must pass the same cases (see api/README.md).
 */
const SOLARI_ADMIN = "usr-solari-admin";
const SOLARI_AGENT = "usr-solari-a1";
const SOLARI_OTHER_AGENT = "usr-solari-a2";
const RC_ADMIN = "usr-rc-admin";

describe("sesión", () => {
  it("sin token responde 401", async () => {
    expect((await call(null, "GET", "/me")).status).toBe(401);
    expect((await call(null, "GET", "/leads")).status).toBe(401);
  });

  it("/me trae organización, marca y módulos activos según el token", async () => {
    const solari = await call<Me>(SOLARI_ADMIN, "GET", "/me");
    expect(solari.data.organization.slug).toBe("solari");
    expect(solari.data.modules.map((m) => m.key)).toEqual(["aguavista", "ai_assistant", "reports"]);

    const rc = await call<Me>(RC_ADMIN, "GET", "/me");
    expect(rc.data.organization.slug).toBe("rioclaro");
    expect(rc.data.modules).toEqual([]);
  });

  it("un usuario dado de baja tiene sesión válida pero responde 403 no_membership, no 401", async () => {
    db().users.find((u) => u.id === SOLARI_AGENT)!.active = false;
    for (const path of ["/me", "/leads", "/modules/aguavista/plan"]) {
      const r = await call<{ code: string }>(SOLARI_AGENT, "GET", path);
      expect(r.status).toBe(403);
      expect(r.data.code).toBe("no_membership");
    }
    expect((await call(SOLARI_ADMIN, "GET", "/me")).status).toBe(200);
  });

  it("con login de Supabase y la API simulada, el email del token elige el usuario de prueba", async () => {
    const claims = { sub: "6f0c…", role: "authenticated", email: "Carlos@solari.demo", org_id: "uuid-de-la-org", org_role: "agent" };
    const me = await callWithToken<Me>(fakeJwt(claims), "GET", "/me");
    expect(me.status).toBe(200);
    expect(me.data.user.id).toBe(SOLARI_AGENT);

    // The hook leaves org_id out when there is no active membership.
    const { org_id: _o, org_role: _r, ...noOrg } = claims;
    const r = await callWithToken<{ code: string }>(fakeJwt(noOrg), "GET", "/me");
    expect(r.status).toBe(403);
    expect(r.data.code).toBe("no_membership");
    expect((await callWithToken(fakeJwt({ ...claims, email: "nadie@otra.com" }), "GET", "/me")).status).toBe(403);
    expect((await callWithToken("no-es-un-jwt", "GET", "/me")).status).toBe(401);
    expect((await callWithToken("a.%%%.b", "GET", "/me")).status).toBe(401);
  });

  it("la marca pública se pide por slug, sin sesión", async () => {
    const r = await call<{ branding: { display_name: string } }>(null, "GET", "/public/organizations/solari/branding");
    expect(r.status).toBe(200);
    expect(r.data.branding.display_name).toBe("Solari");
    expect((await call(null, "GET", "/public/organizations/nadie/branding")).status).toBe(404);
  });
});

describe("aislamiento entre organizaciones", () => {
  it("cada organización ve solo sus leads, clientes, catálogo y etapas", async () => {
    const solari = await call<Lead[]>(SOLARI_ADMIN, "GET", "/leads");
    const rc = await call<Lead[]>(RC_ADMIN, "GET", "/leads");
    expect(solari.data).toHaveLength(14);
    expect(rc.data).toHaveLength(3);
    const ids = new Set(solari.data.map((l) => l.id));
    expect(rc.data.some((l) => ids.has(l.id))).toBe(false);

    const stages = await call<Stage[]>(RC_ADMIN, "GET", "/stages");
    expect(stages.data.every((s) => s.id.startsWith("org-rioclaro:"))).toBe(true);

    const devs = await call<unknown[]>(RC_ADMIN, "GET", "/developments");
    expect(devs.data).toHaveLength(2);
  });

  it("un recurso de otra organización responde 404, también al editar", async () => {
    const solariLead = (await call<Lead[]>(SOLARI_ADMIN, "GET", "/leads")).data[0];
    expect((await call(RC_ADMIN, "GET", `/leads/${solariLead.id}`)).status).toBe(404);
    expect((await call(RC_ADMIN, "PATCH", `/leads/${solariLead.id}`, { stage_id: "org-rioclaro:st-won" })).status).toBe(404);
    expect((await call(RC_ADMIN, "GET", `/clients/${solariLead.client.id}`)).status).toBe(404);
    expect((await call(RC_ADMIN, "GET", "/units/unit-2451")).status).toBe(404);
  });

  it("no se pueden usar etapas, asesores ni inmuebles de otra organización", async () => {
    const lead = (await call<Lead[]>(RC_ADMIN, "GET", "/leads")).data[0];
    expect((await call(RC_ADMIN, "PATCH", `/leads/${lead.id}`, { stage_id: "org-solari:st-won" })).status).toBe(422);
    expect((await call(RC_ADMIN, "PATCH", `/leads/${lead.id}`, { assigned_agent_id: SOLARI_AGENT })).status).toBe(422);
    expect((await call(RC_ADMIN, "PATCH", `/leads/${lead.id}`, { unit_id: "unit-2451" })).status).toBe(404);
  });

  it("el teléfono duplicado se busca solo dentro de la organización", async () => {
    // Río Claro has a client with the same phone as a Solari client (seed): that is allowed.
    const phone = "+595 981 555 101";
    const inRc = await call<ClientSummary[]>(RC_ADMIN, "GET", `/clients?phone=${encodeURIComponent(phone)}`);
    expect(inRc.data).toHaveLength(1);
    expect(inRc.data[0].name).toBe("Marcos B.");

    const again = await call<{ code: string }>(SOLARI_ADMIN, "POST", "/clients", { name: "Otro Marcos", phone: "595981555101" });
    expect(again.status).toBe(409);
    expect(again.data.code).toBe("duplicate_phone");

    const otherOrg = await call(RC_ADMIN, "POST", "/clients", { name: "Nuevo", phone: "+54 376 400 0000" });
    expect(otherOrg.status).toBe(201);
  });
});

describe("teléfono normalizado con el país de la inmobiliaria", () => {
  it("en Solari (Paraguay) la forma local de un número existente es un duplicado y se encuentra igual", async () => {
    const existing = await call<{ id: string }>(SOLARI_AGENT, "POST", "/clients", { name: "Forma internacional", phone: "+595 986 123 456" });
    const local = await call<{ code: string; detail: string }>(SOLARI_AGENT, "POST", "/clients", { name: "Forma local", phone: "0986 123 456" });
    expect([local.status, local.data.code, local.data.detail]).toEqual([409, "duplicate_phone", existing.data.id]);
    for (const phone of ["0986 123 456", "986123456", "595986123456"]) {
      const found = await call<ClientSummary[]>(SOLARI_AGENT, "GET", `/clients?phone=${encodeURIComponent(phone)}`);
      expect(found.data.map((c) => c.id)).toEqual([existing.data.id]);
    }
    const searched = await call<ClientSummary[]>(SOLARI_AGENT, "GET", `/clients?q=${encodeURIComponent("0986 123")}`);
    expect(searched.data.map((c) => c.id)).toContain(existing.data.id);
  });

  it("en Río Claro (Argentina) se comparan solo los dígitos, como antes", async () => {
    await call(RC_ADMIN, "POST", "/clients", { name: "Con prefijo", phone: "+54 376 488 0001" });
    const local = await call(RC_ADMIN, "POST", "/clients", { name: "Sin prefijo", phone: "0376 488 0001" });
    expect(local.status).toBe(201);
  });
});

describe("módulo aguavista", () => {
  it("responde solo a la organización que lo tiene activo", async () => {
    const solari = await call<{ financing_plans: unknown[] }>(SOLARI_AGENT, "GET", "/modules/aguavista/plan");
    expect(solari.status).toBe(200);
    expect(solari.data.financing_plans).toHaveLength(3);
    expect((await call(RC_ADMIN, "GET", "/modules/aguavista/plan")).status).toBe(404);
  });
});

describe("módulo aguavista: lotes del master plan", () => {
  type Lot = { unit_id: string; status: string; polygon: number[][] | null; open_lead_count: number };

  it("lista los lotes con polígono solo para Solari", async () => {
    const r = await call<Lot[]>(SOLARI_AGENT, "GET", "/modules/aguavista/lots");
    expect(r.status).toBe(200);
    expect(r.data).toHaveLength(56);
    expect(r.data.every((l) => (l.polygon?.length ?? 0) >= 3)).toBe(true);
    expect(r.data.some((l) => l.open_lead_count > 0)).toBe(true);
    expect((await call(RC_ADMIN, "GET", "/modules/aguavista/lots")).status).toBe(404);
  });

  it("cambiar el estado del lote cambia el estado de la unidad", async () => {
    const lot = (await call<Lot[]>(SOLARI_AGENT, "GET", "/modules/aguavista/lots")).data.find((l) => l.status === "disponible")!;
    const r = await call<Lot>(SOLARI_AGENT, "PATCH", `/modules/aguavista/lots/${lot.unit_id}`, { status: "reservado" });
    expect(r.status).toBe(200);
    expect(r.data.status).toBe("reservado");
    expect((await call<{ status: string }>(SOLARI_AGENT, "GET", `/units/${lot.unit_id}`)).data.status).toBe("reservado");
    expect((await call(SOLARI_AGENT, "PATCH", `/modules/aguavista/lots/${lot.unit_id}`, { status: "regalado" })).status).toBe(422);
    expect((await call(RC_ADMIN, "PATCH", `/modules/aguavista/lots/${lot.unit_id}`, { status: "vendido" })).status).toBe(404);
  });

  it("cada cambio de estado guarda quién y cuándo, como la API", async () => {
    type Change = { from_status: string; to_status: string; at: string; by: { id: string; name: string } | null };
    type LotWithChange = Lot & { last_status_change: Change | null };
    const lots = async () => (await call<LotWithChange[]>(SOLARI_AGENT, "GET", "/modules/aguavista/lots")).data;
    const lot = (await lots()).find((l) => l.status === "disponible" && l.last_status_change === null)!;
    expect(lot.last_status_change).toBeNull(); // never changed
    const r = await call<LotWithChange>(SOLARI_ADMIN, "PATCH", `/modules/aguavista/lots/${lot.unit_id}`, { status: "vendido" });
    expect(r.data.last_status_change).toMatchObject({ from_status: "disponible", to_status: "vendido", by: { id: SOLARI_ADMIN, name: "Laura Benítez" } });
    expect((await lots()).find((l) => l.unit_id === lot.unit_id)!.last_status_change).toEqual(r.data.last_status_change);
    // Sending the same status is not a change.
    await call(SOLARI_AGENT, "PATCH", `/modules/aguavista/lots/${lot.unit_id}`, { status: "vendido" });
    expect((await lots()).find((l) => l.unit_id === lot.unit_id)!.last_status_change?.by?.id).toBe(SOLARI_ADMIN);
  });
});

describe("motivo de pérdida", () => {
  type Hist = { type: { key: string }; details: Record<string, unknown> };
  const LOST = "org-solari:st-lost";
  // A lead of its own (nobody else's tests count it), assigned to the agent.
  const newLead = async () => {
    const c = (await call<{ id: string }>(SOLARI_ADMIN, "POST", "/clients", { name: "Perdido Prueba", phone: `+595 979 ${Math.floor(Math.random() * 1e6).toString().padStart(6, "0")}` })).data;
    return (await call<Lead>(SOLARI_ADMIN, "POST", "/leads", { client_id: c.id, channel: "web", operation: "compra", assigned_agent_id: SOLARI_AGENT })).data;
  };
  const patch = (lead: Lead, body: object, who = SOLARI_AGENT) => call<Lead & { title: string }>(who, "PATCH", `/leads/${lead.id}`, body);
  const reasons = async (lead: Lead) =>
    (await call<Hist[]>(SOLARI_AGENT, "GET", `/leads/${lead.id}/interactions`)).data.filter((i) => i.type.key === "cambio_etapa").map((i) => i.details.lost_reason ?? null).reverse();

  it("pasar a Perdido guarda el motivo en el lead y en el historial; reabrir lo borra del lead", async () => {
    const lead = await newLead();
    const lost = await patch(lead, { stage_id: LOST, lost_reason: "  No le dieron el crédito  " });
    expect([lost.status, lost.data.lost_reason]).toEqual([200, "No le dieron el crédito"]);
    const reopened = await patch(lead, { stage_id: "org-solari:st-contacted" });
    expect(reopened.data.lost_reason).toBeNull();
    await patch(lead, { stage_id: LOST, lost_reason: "Se mudó" });
    expect(await reasons(lead)).toEqual(["No le dieron el crédito", null, "Se mudó"]);
  });

  it("se edita estando en Perdido; vacío es null; con otra etapa es 422, como la API", async () => {
    const lead = await newLead();
    const bad = await patch(lead, { lost_reason: "Precio" });
    expect([bad.status, bad.data.title]).toEqual([422, "El motivo es solo para leads perdidos"]);
    expect((await patch(lead, { stage_id: "org-solari:st-won", lost_reason: "Precio" })).status).toBe(422);
    await patch(lead, { stage_id: LOST, lost_reason: "Precio" });
    expect((await patch(lead, { lost_reason: "Precio y ubicación" })).data.lost_reason).toBe("Precio y ubicación");
    expect((await patch(lead, { lost_reason: "   " })).data.lost_reason).toBeNull();
    expect(await reasons(lead)).toEqual(["Precio"]); // editing it is not a new stage change
  });

  it("rechaza el motivo que la API no puede guardar, y el asesor solo lo da en sus leads", async () => {
    const lead = await newLead();
    const title = async (reason: string) => (await patch(lead, { stage_id: LOST, lost_reason: reason })).data.title;
    expect(await title("Caro\u0000")).toBe("Motivo: tiene un carácter inválido");
    expect(await title("x\ud800")).toBe("Motivo: tiene un carácter inválido");
    expect(await title("x".repeat(501))).toBe("Motivo: hasta 500 caracteres");
    expect((await patch(lead, { stage_id: LOST, lost_reason: "\u{1F600}".repeat(500) })).status).toBe(200); // code points
    expect((await patch(lead, { lost_reason: 5 })).status).toBe(422);
    expect((await patch(lead, { lost_reason: "Precio" }, SOLARI_OTHER_AGENT)).status).toBe(403);
  });
});

describe("permisos sobre leads", () => {
  const leadOf = async (agent: string) => (await call<Lead[]>(SOLARI_ADMIN, "GET", `/leads?agent_id=${agent}`)).data[0];

  it("un asesor cambia la etapa de sus leads pero no la de otros", async () => {
    const mine = await leadOf(SOLARI_AGENT);
    const ok = await call<Lead>(SOLARI_AGENT, "PATCH", `/leads/${mine.id}`, { stage_id: "org-solari:st-offer" });
    expect(ok.status).toBe(200);
    expect(ok.data.stage_id).toBe("org-solari:st-offer");

    const theirs = await leadOf(SOLARI_OTHER_AGENT);
    expect((await call(SOLARI_AGENT, "PATCH", `/leads/${theirs.id}`, { stage_id: "org-solari:st-offer" })).status).toBe(403);
  });

  it("solo un admin reasigna", async () => {
    const mine = await leadOf(SOLARI_AGENT);
    expect((await call(SOLARI_AGENT, "PATCH", `/leads/${mine.id}`, { assigned_agent_id: SOLARI_OTHER_AGENT })).status).toBe(403);
    const r = await call<Lead>(SOLARI_ADMIN, "PATCH", `/leads/${mine.id}`, { assigned_agent_id: SOLARI_OTHER_AGENT });
    expect(r.status).toBe(200);
    expect(r.data.assigned_agent?.id).toBe(SOLARI_OTHER_AGENT);
  });

  it("la reasignación queda en el historial con los dos nombres y no cuenta como contacto", async () => {
    type Entry = { type: { key: string }; details: Record<string, unknown>; author: { id: string } | null };
    const mine = await leadOf(SOLARI_AGENT);
    // An agent may send their own lead's assignee unchanged; that is not a reassignment.
    expect((await call(SOLARI_AGENT, "PATCH", `/leads/${mine.id}`, { assigned_agent_id: SOLARI_AGENT, channel: "otro" })).status).toBe(200);
    expect((await call(SOLARI_AGENT, "PATCH", `/leads/${mine.id}`, { assigned_agent_id: null })).status).toBe(403);

    const before = mine.last_interaction_at;
    const r = await call<Lead>(SOLARI_ADMIN, "PATCH", `/leads/${mine.id}`, { assigned_agent_id: SOLARI_OTHER_AGENT });
    expect(r.data.last_interaction_at).toBe(before);
    expect((await call<Lead>(SOLARI_ADMIN, "PATCH", `/leads/${mine.id}`, { assigned_agent_id: null })).data.assigned_agent).toBeNull();

    const history = (await call<Entry[]>(SOLARI_ADMIN, "GET", `/leads/${mine.id}/interactions`)).data.filter((i) => i.type.key === "reasignacion");
    expect(history.map((i) => [i.details, i.author?.id])).toEqual([
      [{ from_agent: { id: SOLARI_OTHER_AGENT, name: "Ana Sosa" }, to_agent: null }, SOLARI_ADMIN],
      [{ from_agent: { id: SOLARI_AGENT, name: "Carlos Ríos" }, to_agent: { id: SOLARI_OTHER_AGENT, name: "Ana Sosa" } }, SOLARI_ADMIN],
    ]);
  });

  it("etapa, canal u operación en null y el inmueble que queda se validan", async () => {
    const mine = await leadOf(SOLARI_AGENT);
    const title = async (body: unknown) => (await call<{ title: string }>(SOLARI_AGENT, "PATCH", `/leads/${mine.id}`, body)).data.title;
    expect(await title({ stage_id: null })).toBe("Elegí una etapa");
    expect(await title({ channel: null })).toBe("Elegí el canal y la operación");

    const units = db().units.filter((u) => u.org_id === "org-solari");
    const inDev = units.find((u) => u.development_id !== null)!;
    const otherDev = db().developments.find((d) => d.org_id === "org-solari" && d.id !== inDev.development_id)!;
    // A unit alone replaces the development; adding a development the unit is not in is 422.
    const withUnit = await call<Lead>(SOLARI_AGENT, "PATCH", `/leads/${mine.id}`, { unit_id: inDev.id });
    expect(withUnit.data.property).toMatchObject({ kind: "unit", id: inDev.id });
    expect(db().leads.find((l) => l.id === mine.id)!.development_id).toBeNull();
    expect(await title({ development_id: otherDev.id })).toBe("La unidad no es de ese desarrollo");
    expect((await call(SOLARI_AGENT, "PATCH", `/leads/${mine.id}`, { development_id: inDev.development_id })).status).toBe(200);
  });

  it("un id en blanco es ninguno, como en la API", async () => {
    const mine = await leadOf(SOLARI_AGENT);
    const r = await call<Lead>(SOLARI_ADMIN, "PATCH", `/leads/${mine.id}`, { unit_id: "", development_id: " ", assigned_agent_id: "" });
    expect([r.status, r.data.property, r.data.assigned_agent]).toEqual([200, null, null]);
    expect((await call<Lead[]>(SOLARI_ADMIN, "GET", "/leads?agent_id=none")).data.map((l) => l.id)).toContain(mine.id);

    const client = (await call<ClientSummary[]>(SOLARI_ADMIN, "GET", "/clients")).data[0];
    const created = await call<Lead>(SOLARI_ADMIN, "POST", "/leads", { client_id: client.id, channel: "web", operation: "compra", unit_id: "", stage_id: "", assigned_agent_id: "" });
    expect([created.status, created.data.property, created.data.assigned_agent, created.data.stage_id]).toEqual([201, null, null, "org-solari:st-new"]);

    // An id that is not text is 422 with the API's generic title, not a crash.
    for (const [method, path, body] of [
      ["PATCH", `/leads/${mine.id}`, { unit_id: 5 }],
      ["PATCH", `/leads/${mine.id}`, { assigned_agent_id: { id: "x" } }],
      ["POST", "/leads", { client_id: client.id, channel: "web", operation: "compra", development_id: 7 }],
    ] as const) {
      const bad = await call<{ title: string; code: string }>(SOLARI_ADMIN, method, path, body);
      expect([bad.status, bad.data.code, bad.data.title]).toEqual([422, "invalid", "Revisá los datos enviados"]);
    }
  });

  it("a alguien dado de baja no se le asignan leads nuevos, pero conserva los que tenía", async () => {
    const theirs = await leadOf(SOLARI_OTHER_AGENT);
    db().users.find((u) => u.id === SOLARI_OTHER_AGENT)!.active = false;
    const agents = await call<{ id: string }[]>(SOLARI_ADMIN, "GET", "/agents");
    expect(agents.data.map((a) => a.id)).not.toContain(SOLARI_OTHER_AGENT);

    const mine = await leadOf(SOLARI_AGENT);
    expect((await call(SOLARI_ADMIN, "PATCH", `/leads/${mine.id}`, { assigned_agent_id: SOLARI_OTHER_AGENT })).status).toBe(422);
    const client = (await call<ClientSummary[]>(SOLARI_ADMIN, "GET", "/clients")).data[0];
    expect((await call(SOLARI_ADMIN, "POST", "/leads", { client_id: client.id, channel: "web", operation: "compra", assigned_agent_id: SOLARI_OTHER_AGENT })).status).toBe(422);

    // Their lead still shows them, can be edited and reassigned.
    const kept = await call<Lead>(SOLARI_ADMIN, "PATCH", `/leads/${theirs.id}`, { channel: "otro" });
    expect(kept.status).toBe(200);
    expect(kept.data.assigned_agent?.id).toBe(SOLARI_OTHER_AGENT);
    expect((await call(SOLARI_ADMIN, "PATCH", `/leads/${theirs.id}`, { assigned_agent_id: SOLARI_AGENT })).status).toBe(200);
  });

  it("un lead creado por un asesor queda asignado a ese asesor", async () => {
    const client = (await call<ClientSummary[]>(SOLARI_AGENT, "GET", "/clients")).data[0];
    const r = await call<Lead>(SOLARI_AGENT, "POST", "/leads", { client_id: client.id, channel: "whatsapp", operation: "compra", assigned_agent_id: SOLARI_ADMIN });
    expect(r.status).toBe(201);
    expect(r.data.assigned_agent?.id).toBe(SOLARI_AGENT);
    expect(r.data.stage_id).toBe("org-solari:st-new");
  });
});

describe("filtros de leads", () => {
  it("filtra por etapa, sin asignar, canal, desarrollo y texto", async () => {
    const all = (await call<Lead[]>(SOLARI_ADMIN, "GET", "/leads")).data;
    const byStage = (await call<Lead[]>(SOLARI_ADMIN, "GET", "/leads?stage_id=org-solari:st-new")).data;
    expect(byStage.every((l) => l.stage_id === "org-solari:st-new")).toBe(true);

    const unassigned = (await call<Lead[]>(SOLARI_ADMIN, "GET", "/leads?agent_id=none")).data;
    expect(unassigned.every((l) => l.assigned_agent === null)).toBe(true);
    expect(unassigned.length).toBeGreaterThan(0);

    const wa = (await call<Lead[]>(SOLARI_ADMIN, "GET", "/leads?channel=whatsapp")).data;
    expect(wa).toHaveLength(all.filter((l) => l.channel === "whatsapp").length);

    // Leads on an Aguavista lot count as leads of the Aguavista development.
    const agua = (await call<Lead[]>(SOLARI_ADMIN, "GET", "/leads?development_id=dev-42")).data;
    expect(agua.length).toBeGreaterThan(0);

    const q = (await call<Lead[]>(SOLARI_ADMIN, "GET", "/leads?q=benítez")).data;
    expect(q.map((l) => l.client.name)).toContain("Marcos Benítez");
  });

  it("la búsqueda libre ignora mayúsculas y tildes, como la API", async () => {
    const names = async (path: string) => (await call<{ name: string }[]>(SOLARI_ADMIN, "GET", path)).data.map((c) => c.name);
    for (const q of ["lucia fernandez", "LUCIA FERNANDEZ", "Lucía Fernández", "lúcia fernández"]) {
      expect(await names(`/clients?q=${encodeURIComponent(q)}`)).toEqual(["Lucía Fernández"]);
    }
    const leads = (await call<Lead[]>(SOLARI_ADMIN, "GET", "/leads?q=BENITEZ")).data;
    expect(leads.map((l) => l.client.name)).toContain("Marcos Benítez");
    expect(await names("/developments?q=asuncion")).toContain("SOHO FLATS");
    const units = async (q: string) => (await call<{ id: string }[]>(SOLARI_ADMIN, "GET", `/units?q=${encodeURIComponent(q)}`)).data.map((u) => u.id);
    const accented = await units("Encarnación");
    expect(accented.length).toBeGreaterThan(0);
    expect(await units("encarnacion")).toEqual(accented);
    // Wildcards are literal: an underscore is not "any letter".
    expect(await names("/clients?q=luc_a")).toEqual([]);
    for (const q of ["\uff05", "\uff3f", "luc\uff3fa"]) expect(await names(`/clients?q=${encodeURIComponent(q)}`)).toEqual([]);
  });
});

describe("filtro de leads por período", () => {
  // Three Solari leads moved to 2001 (no other lead is that old), around one day in -03:00, like the API test.
  function dated() {
    const [a, b, c] = db().leads.filter((l) => l.org_id === "org-solari");
    a.created_at = "2001-03-01T02:59:59.000Z"; // 23:59:59 of the 28th in -03:00
    b.created_at = "2001-03-01T03:00:00.000Z"; // 00:00 of the 1st in -03:00
    c.created_at = "2001-03-02T03:00:00.000Z"; // 00:00 of the 2nd: the first moment outside the day
    return { night_before: a.id, first_second: b.id, next_day: c.id };
  }
  const ids = async (query: Record<string, string>) =>
    (await call<Lead[]>(SOLARI_AGENT, "GET", `/leads?${new URLSearchParams(query)}`)).data.map((l) => l.id);

  it("un día en la zona del navegador incluye su comienzo y excluye su final", async () => {
    const d = dated();
    expect(await ids({ created_from: "2001-03-01T00:00:00-03:00", created_to: "2001-03-02T00:00:00-03:00" })).toEqual([d.first_second]);
    expect(await ids({ created_from: "2001-03-01T03:00Z", created_to: "2001-03-02T03:00:00Z" })).toEqual([d.first_second]);
    // URLSearchParams encodes the + of an offset ahead of UTC.
    expect(await ids({ created_from: "2001-03-01T06:00:00+03:00", created_to: "2001-03-02T03:00:00.000Z" })).toEqual([d.first_second]);
    expect(await ids({ created_to: "2001-03-01T00:00:00-03:00" })).toEqual([d.night_before]);
    const since = await ids({ created_from: "2001-03-02T00:00:00-03:00" });
    expect(since).toContain(d.next_day);
    expect(since).not.toContain(d.first_second);
    expect(await ids({ created_from: "2001-03-01T03:00:00Z", created_to: "2001-03-01T03:00:00Z" })).toEqual([]);
    // Far years are accepted, like the API (a year from 0 to 99 is not 1900 + year).
    expect(await ids({ created_to: "0050-06-01T00:00:00Z" })).toEqual([]);
    expect((await ids({ created_from: "0050-06-01T00:00:00Z" })).length).toBeGreaterThan(3);
    expect(await ids({ created_from: "9999-12-31T23:59:59-03:00" })).toEqual([]);
  });

  it("sin zona o con otro formato es 422, como la API", async () => {
    const bad = [
      "2001-03-01",
      "2001-03-01T00:00:00",
      "",
      "   ",
      "2001-03-01 00:00:00-03:00",
      "2001-03-01T00:00:00 03:00",
      "2001-02-30T00:00:00Z",
      "2001-03-01T24:00:00Z",
      "2001-03-01T00:00:00+24:00",
      "2001-03-01T00:00:00+03:60",
      "2001-03-01T00:00:00.1234567Z",
      "2001-03-01T00:00:00Z\n",
      "2001-03-01T00:00:00Z\u0000",
      "1".repeat(5000),
    ];
    for (const value of bad) {
      for (const [key, label] of [["created_from", "Desde"], ["created_to", "Hasta"]]) {
        const r = await call<{ title: string; detail: string }>(SOLARI_ADMIN, "GET", `/leads?${new URLSearchParams({ [key]: value })}`);
        expect([value, r.status, r.data.title, r.data.detail]).toEqual([value, 422, `${label}: usá fecha, hora y zona (por ejemplo 2026-12-01T00:00:00-03:00)`, key]);
      }
    }
    const r = await call<{ title: string; detail: string }>(SOLARI_ADMIN, "GET", `/leads?${new URLSearchParams({ created_from: "2001-03-02T00:00:00-03:00", created_to: "2001-03-01T00:00:00-03:00" })}`);
    expect([r.status, r.data.title, r.data.detail]).toEqual([422, "El período termina antes de empezar", "created_to"]);
  });
});

describe("validación de textos y del inmueble", () => {
  it("rechaza NUL, textos más largos que el contrato y un email mal escrito, con el mensaje de la API", async () => {
    const title = async (method: string, path: string, body?: unknown) => {
      const r = await call<{ title: string; code: string }>(SOLARI_AGENT, method, path, body);
      expect([r.status, r.data.code]).toEqual([422, "invalid"]);
      return r.data.title;
    };
    expect(await title("POST", "/clients", { name: "Ana\u0000", phone: "+595 974 000 001" })).toBe("Nombre: tiene un carácter inválido");
    expect(await title("POST", "/clients", { name: "Ana\ud800", phone: "+595 974 000 008" })).toBe("Nombre: tiene un carácter inválido");
    // The limit counts characters (code points), like the API: 200 emoji fit, 201 don't.
    expect((await call(SOLARI_AGENT, "POST", "/clients", { name: "\u{1F600}".repeat(200), phone: "+595 974 000 006" })).status).toBe(201);
    expect(await title("POST", "/clients", { name: "\u{1F600}".repeat(201), phone: "+595 974 000 007" })).toBe("Nombre: hasta 200 caracteres");
    expect(await title("POST", "/clients", { name: "Ana", phone: "9".repeat(31) })).toBe("Teléfono: hasta 30 caracteres");
    expect(await title("POST", "/clients", { name: "Ana", phone: "+595 974 000 002", email: "no es mail" })).toBe("Revisá el email");
    expect(await title("POST", "/clients", { name: "Ana", phone: "+595 974 000 003", notes: "n".repeat(5001) })).toBe("Notas: hasta 5000 caracteres");
    expect(await title("GET", `/clients?q=${"a".repeat(201)}`)).toBe("Búsqueda: hasta 200 caracteres");
    expect(await title("GET", "/leads?q=a%00")).toBe("Búsqueda: tiene un carácter inválido");
    expect(await title("GET", "/developments?q=a%00")).toBe("Búsqueda: tiene un carácter inválido");
    expect(await title("GET", `/developments?city=${"c".repeat(201)}`)).toBe("Ciudad: hasta 200 caracteres");
    expect(await title("GET", `/units?q=${"u".repeat(201)}`)).toBe("Búsqueda: hasta 200 caracteres");
    expect(await title("GET", "/units?kind=chalet")).toBe("Revisá los datos enviados");
    expect(await title("GET", "/leads?channel=")).toBe("Revisá los datos enviados");

    const client = (await call<{ id: string }>(SOLARI_AGENT, "POST", "/clients", { name: "Ana", phone: "+595 974 000 004", email: " " })).data;
    expect((await call<{ email: string | null }>(SOLARI_AGENT, "GET", `/clients/${client.id}`)).data.email).toBeNull();
    expect(await title("PATCH", `/clients/${client.id}`, { email: "sin-arroba" })).toBe("Revisá el email");
    expect(await title("POST", "/leads", { client_id: client.id, channel: "web", operation: "compra", note: "x".repeat(5001) })).toBe("Nota: hasta 5000 caracteres");
  });

  it("un filtro de id presente pero vacío no trae nada; ausente trae todo, como en la API", async () => {
    const units = (await call<unknown[]>(SOLARI_AGENT, "GET", "/units")).data;
    expect(units.length).toBeGreaterThan(0);
    expect((await call<unknown[]>(SOLARI_AGENT, "GET", "/units?development_id=")).data).toEqual([]);
    for (const key of ["stage_id", "agent_id", "development_id", "unit_id"])
      expect((await call<unknown[]>(SOLARI_AGENT, "GET", `/leads?${key}=`)).data).toEqual([]);
  });

  it("buscar por teléfono sin dígitos (o en blanco) no trae a nadie", async () => {
    for (const phone of ["", "%20%20%20", "sin-digitos"]) {
      const r = await call<ClientSummary[]>(SOLARI_AGENT, "GET", `/clients?phone=${phone}`);
      expect([r.status, r.data]).toEqual([200, []]);
    }
  });

  it("un texto que no es texto da 422 con el título genérico, no rompe", async () => {
    const client = (await call<{ id: string }>(SOLARI_ADMIN, "POST", "/clients", { name: "Tipos", phone: "+595 974 000 008" })).data;
    for (const [method, path, body] of [
      ["POST", "/clients", { name: 5, phone: "+595 974 000 009" }],
      ["POST", "/clients", { name: "Ana", phone: 595974000010 }],
      ["PATCH", `/clients/${client.id}`, { notes: 3 }],
    ] as const) {
      const bad = await call<{ title: string; code: string }>(SOLARI_ADMIN, method, path, body);
      expect([bad.status, bad.data.code, bad.data.title]).toEqual([422, "invalid", "Revisá los datos enviados"]);
    }
    const noName = await call<{ title: string }>(SOLARI_ADMIN, "PATCH", `/clients/${client.id}`, { name: null });
    expect([noName.status, noName.data.title]).toEqual([422, "Completá el nombre"]);
  });

  it("una unidad y un desarrollo juntos tienen que coincidir", async () => {
    const units = db().units.filter((u) => u.org_id === "org-solari");
    const inDev = units.find((u) => u.development_id !== null)!;
    const otherDev = db().developments.find((d) => d.org_id === "org-solari" && d.id !== inDev.development_id)!;
    const client = (await call<{ id: string }>(SOLARI_ADMIN, "POST", "/clients", { name: "Pedro", phone: "+595 974 000 005" })).data;
    const base = { client_id: client.id, channel: "web", operation: "compra", unit_id: inDev.id };
    const bad = await call<{ title: string }>(SOLARI_ADMIN, "POST", "/leads", { ...base, development_id: otherDev.id });
    expect([bad.status, bad.data.title]).toEqual([422, "La unidad no es de ese desarrollo"]);
    expect((await call(SOLARI_ADMIN, "POST", "/leads", { ...base, development_id: inDev.development_id })).status).toBe(201);
  });
});

describe("interacciones", () => {
  type It = { id: string; key: string; system: boolean; fields: string };
  type Int = { id: string; lead_id: string; type: { key: string }; body: string | null; details: Record<string, unknown>; author: { id: string } | null; occurred_at: string; lead_label?: string | null };
  const typeId = async (user: string, key: string) => (await call<It[]>(user, "GET", "/interaction-types")).data.find((t) => t.key === key)!.id;
  const leadOf = async (agent: string) => (await call<Lead[]>(SOLARI_ADMIN, "GET", `/leads?agent_id=${agent}`)).data[0];

  it("los tipos son de cada organización y los de sistema vienen marcados", async () => {
    const solari = (await call<It[]>(SOLARI_AGENT, "GET", "/interaction-types")).data;
    const rc = (await call<It[]>(RC_ADMIN, "GET", "/interaction-types")).data;
    expect(solari.map((t) => t.key)).toEqual(["nota", "llamada", "mensaje", "visita", "presupuesto", "financiacion", "oferta", "cambio_etapa", "reasignacion"]);
    expect(solari.filter((t) => t.system).map((t) => t.key)).toEqual(["cambio_etapa", "reasignacion"]);
    expect(rc.every((t) => t.id.startsWith("org-rioclaro:"))).toBe(true);
  });

  it("el asesor registra en sus leads, actualiza la última interacción y figura como autor", async () => {
    const lead = await leadOf(SOLARI_AGENT);
    const r = await call<Int>(SOLARI_AGENT, "POST", `/leads/${lead.id}/interactions`, { type_id: await typeId(SOLARI_AGENT, "llamada"), body: "Lo llamé, pide fotos" });
    expect(r.status).toBe(201);
    expect(r.data.author?.id).toBe(SOLARI_AGENT);
    const list = (await call<Int[]>(SOLARI_AGENT, "GET", `/leads/${lead.id}/interactions`)).data;
    expect(list[0].id).toBe(r.data.id);
    expect((await call<Lead>(SOLARI_AGENT, "GET", `/leads/${lead.id}`)).data.last_interaction_at).toBe(r.data.occurred_at);
  });

  it("en un lead ajeno responde 403; en otra organización, 404", async () => {
    const theirs = await leadOf(SOLARI_OTHER_AGENT);
    const nota = await typeId(SOLARI_AGENT, "nota");
    expect((await call(SOLARI_AGENT, "POST", `/leads/${theirs.id}/interactions`, { type_id: nota, body: "x" })).status).toBe(403);
    expect((await call(RC_ADMIN, "GET", `/leads/${theirs.id}/interactions`)).status).toBe(404);
    expect((await call(RC_ADMIN, "POST", `/leads/${theirs.id}/interactions`, { type_id: await typeId(RC_ADMIN, "nota"), body: "x" })).status).toBe(404);
  });

  it("valida tipo y detalles", async () => {
    const lead = await leadOf(SOLARI_AGENT);
    const post = (b: object) => call(SOLARI_AGENT, "POST", `/leads/${lead.id}/interactions`, b);
    expect((await post({ type_id: await typeId(RC_ADMIN, "nota"), body: "x" })).status).toBe(422);
    expect((await post({ type_id: await typeId(SOLARI_AGENT, "cambio_etapa") })).status).toBe(422);
    expect((await post({ type_id: await typeId(SOLARI_AGENT, "nota"), body: "  " })).status).toBe(422);
    const presupuesto = await typeId(SOLARI_AGENT, "presupuesto");
    expect((await post({ type_id: presupuesto, details: { amount: 0, currency: "USD" } })).status).toBe(422);
    const ok = await call<Int>(SOLARI_AGENT, "POST", `/leads/${lead.id}/interactions`, { type_id: presupuesto, details: { amount: 45000, currency: "USD", extra: 1 } });
    expect(ok.status).toBe(201);
    expect(ok.data.details).toEqual({ amount: 45000, currency: "USD" });
    const future = new Date(Date.now() + 86_400_000).toISOString();
    expect((await post({ type_id: await typeId(SOLARI_AGENT, "nota"), body: "x", occurred_at: future })).status).toBe(422);
  });

  it("rechaza con 422 el texto y los detalles que la API no puede guardar, con los mismos mensajes", async () => {
    const lead = await leadOf(SOLARI_AGENT);
    const nota = await typeId(SOLARI_AGENT, "nota");
    const title = async (b: object) => {
      const r = await call<{ title: string; code: string }>(SOLARI_AGENT, "POST", `/leads/${lead.id}/interactions`, { type_id: nota, ...b });
      expect([r.status, r.data.code]).toEqual([422, "invalid"]);
      return r.data.title;
    };
    expect(await title({ body: "x".repeat(5001) })).toBe("Texto: hasta 5000 caracteres");
    expect(await title({ body: "Llamé\u0000" })).toBe("Texto: tiene un carácter inválido");
    expect(await title({ body: "Llam\ud800" })).toBe("Texto: tiene un carácter inválido"); // a lone surrogate
    expect(await title({ body: "x", details: { plan_name: "\udfff" } })).toBe("Los datos tienen un carácter inválido");
    expect(await title({ body: "x", details: { notes: "y".repeat(5000) } })).toBe("Los datos de la interacción son demasiado largos");
    expect(await title({ body: "x", details: ["no", "es", "objeto"] })).toBe("Revisá los datos de la interacción");
    // The 4 KB are compact JSON bytes, like the API: {"notes":"y…"} is 12 bytes plus the text.
    expect((await call(SOLARI_AGENT, "POST", `/leads/${lead.id}/interactions`, { type_id: nota, body: "x", details: { notes: "y".repeat(4084) } })).status).toBe(201);
    expect(await title({ body: "x", details: { notes: "y".repeat(4085) } })).toBe("Los datos de la interacción son demasiado largos");
    // A well-formed pair (an emoji) is fine.
    expect((await call(SOLARI_AGENT, "POST", `/leads/${lead.id}/interactions`, { type_id: nota, body: "\u{1F600}".repeat(5000) })).status).toBe(201);
  });

  it("cambiar la etapa deja registro con la etapa anterior y la nueva", async () => {
    const lead = await leadOf(SOLARI_AGENT);
    await call(SOLARI_AGENT, "PATCH", `/leads/${lead.id}`, { stage_id: "org-solari:st-visit-done" });
    const last = (await call<Int[]>(SOLARI_AGENT, "GET", `/leads/${lead.id}/interactions`)).data[0];
    expect(last.type.key).toBe("cambio_etapa");
    expect(last.details).toEqual({ from_stage_id: lead.stage_id, to_stage_id: "org-solari:st-visit-done" });
  });

  it("la nota del alta queda como primera interacción", async () => {
    const client = await call<{ id: string }>(SOLARI_AGENT, "POST", "/clients", { name: "Nueva Consulta", phone: "+595 985 000 777" });
    const r = await call<Lead>(SOLARI_AGENT, "POST", "/leads", { client_id: client.data.id, channel: "instagram", operation: "compra", note: "Vio el reel del lago" });
    expect(r.data.last_interaction_at).not.toBeNull();
    const list = (await call<Int[]>(SOLARI_AGENT, "GET", `/leads/${r.data.id}/interactions`)).data;
    expect(list).toHaveLength(1);
    expect(list[0]).toMatchObject({ type: { key: "nota" }, body: "Vio el reel del lago" });
  });

  it("el historial del cliente junta las interacciones de todos sus leads", async () => {
    const lead = (await call<Lead[]>(SOLARI_ADMIN, "GET", "/leads")).data.find((l) => l.last_interaction_at)!;
    const hist = await call<Int[]>(SOLARI_ADMIN, "GET", `/clients/${lead.client.id}/interactions`);
    expect(hist.status).toBe(200);
    expect(hist.data.length).toBeGreaterThan(0);
    expect(hist.data.every((i) => "lead_label" in i)).toBe(true);
    expect((await call(RC_ADMIN, "GET", `/clients/${lead.client.id}/interactions`)).status).toBe(404);
  });
});

describe("módulo ai_assistant", () => {
  const post = (user: string, text: string, source = "pegado") => call<LeadProposal & { code?: string }>(user, "POST", "/ai/lead-proposals", { text, source });

  it("propone cliente, lead e interacción sin guardar nada", async () => {
    const before = { clients: db().clients.length, leads: db().leads.length, interactions: db().interactions.length };
    const r = await post(SOLARI_AGENT, "Hola, soy Andrea Gómez, mi número es +595 985 123 456. Vi un lote en Instagram y quiero comprar con financiación.");
    expect(r.status).toBe(200);
    expect(r.data.client).toEqual({ name: "Andrea Gómez", phone: "+595 985 123 456", email: null });
    expect(r.data.existing_client).toBeNull();
    expect(r.data.lead).toMatchObject({ channel: "instagram", operation: "compra" });
    expect(r.data.interaction.body).toContain("Andrea");
    expect(db().clients.length).toBe(before.clients);
    expect(db().leads.length).toBe(before.leads);
    expect(db().interactions.length).toBe(before.interactions);
  });

  it("marca lo que falta en vez de inventarlo", async () => {
    const r = await post(SOLARI_AGENT, "Me escribió alguien preguntando por precios", "dictado");
    expect(r.status).toBe(200);
    expect(r.data.client).toEqual({ name: null, phone: null, email: null });
    expect(r.data.missing).toEqual(expect.arrayContaining(["client.name", "client.phone", "lead.channel", "lead.property"]));
  });

  it("detecta al cliente que ya existe por teléfono, aunque esté escrito distinto", async () => {
    const r = await post(SOLARI_AGENT, "Marcos Benítez de nuevo, 0981 555 101, quiere visitar el lote");
    expect(r.data.existing_client?.name).toBe("Marcos Benítez");
    expect(r.data.interaction.type_id).toBe(db().interaction_types.find((t) => t.org_id === "org-solari" && t.key === "visita")!.id);
  });

  it("no existe para una inmobiliaria sin el módulo, ni para otra sin sesión", async () => {
    expect((await post(RC_ADMIN, "Hola, soy Ana Pérez 3764 123456")).status).toBe(404);
    expect((await call(null, "POST", "/ai/lead-proposals", { text: "hola", source: "pegado" })).status).toBe(401);
  });

  it("rechaza texto vacío, demasiado largo o con fuente inválida", async () => {
    expect((await post(SOLARI_AGENT, "   ")).status).toBe(422);
    expect((await post(SOLARI_AGENT, "a".repeat(20001))).status).toBe(422);
    expect((await post(SOLARI_AGENT, "hola", "audio")).status).toBe(422);
  });
});

describe("importación de leads", () => {
  const post = (actor: string, body: unknown) => call<ImportLeadsResult & { title?: string; code?: string }>(actor, "POST", "/imports/leads", body);
  let n = 0;
  const phone = () => `0976 ${String(++n).padStart(6, "0")}`;
  const row = (extra: Record<string, unknown> = {}) => ({ name: "Cliente Importado", phone: phone(), operation: "compra", channel: "whatsapp", ...extra });
  const solariUnit = () => db().units.find((u) => u.org_id === "org-solari" && u.development_id)!;
  const solariClient = () => db().clients.find((c) => c.org_id === "org-solari")!;

  it("la prueba dice qué pasaría fila por fila y no guarda nada, igual que la API", async () => {
    const before = { clients: db().clients.length, leads: db().leads.length };
    const repeated = phone();
    const existing = solariClient();
    const r = await post(SOLARI_ADMIN, {
      dry_run: true,
      rows: [
        row({ phone: repeated, unit_code: solariUnit().code }),
        row({ phone: repeated, operation: "alquiler" }),
        row({ phone: existing.phone, name: "Otro Nombre", operation: "alquiler", unit_code: solariUnit().code }),
        row({ stage: "Inexistente" }),
        row({ name: "", row: 9 }),
      ],
    });
    expect(r.status).toBe(200);
    expect(r.data.rows.map((x) => x.status)).toEqual(["created", "client_existed", "client_existed", "error", "error"]);
    expect(r.data.rows[2].messages).toEqual([`El cliente ya existía como «${existing.name}»: se mantiene ese nombre`]);
    expect(r.data.rows[3].messages).toEqual(["Etapa «Inexistente»: no existe en esta inmobiliaria"]);
    expect(r.data.rows[4]).toMatchObject({ row: 9, messages: ["Nombre: falta"] });
    expect(r.data.summary).toEqual({ total: 5, created: 1, client_existed: 2, skipped: 0, errors: 2 });
    expect(r.data.rows.every((x) => x.client_id === null && x.lead_id === null)).toBe(true);
    expect({ clients: db().clients.length, leads: db().leads.length }).toEqual(before);
  });

  it("importa con la fecha de consulta, la etapa, el asesor y la nota, y volver a importar saltea", async () => {
    const p = phone();
    const unit = solariUnit();
    const rows = [row({ phone: p, stage: "perdido", lost_reason: "Eligió otro", agent_email: "CARLOS@solari.demo", unit_code: unit.code.toLowerCase(), created_on: "15/11/2026", note: "Pidió plano", note_on: 46346 })];
    const r = await post(SOLARI_ADMIN, { dry_run: false, rows });
    expect(r.data.rows[0].status).toBe("created");
    const lead = db().leads.find((l) => l.id === r.data.rows[0].lead_id)!;
    expect(lead).toMatchObject({ created_via: "import", created_at: "2026-11-15T15:00:00.000Z", assigned_agent_id: "usr-solari-a1", unit_id: unit.id, development_id: null, lost_reason: "Eligió otro" });
    expect(lead.last_interaction_at).toBe("2026-11-20T15:00:00.000Z"); // Excel's day 46346
    expect((await post(SOLARI_ADMIN, { dry_run: false, rows })).data.rows[0]).toMatchObject({ status: "skipped", messages: ["Ya existe esta consulta para este cliente"] });
  });

  it("cada fila se valida como en la API", async () => {
    const future = new Date(Date.now() + 3 * 86400000);
    const fut = `${future.getUTCDate()}/${future.getUTCMonth() + 1}/${future.getUTCFullYear()}`;
    const cases: Array<[Record<string, unknown>, string]> = [
      [{ phone: "0981" }, "Teléfono: con característica, al menos 6 dígitos"],
      [{ operation: "venta" }, "Operación: compra, alquiler"],
      [{ created_on: "31/02/2026" }, "Fecha de consulta: esa fecha no existe"],
      [{ created_on: "2026-11-15" }, "Fecha de consulta: dd/mm/aaaa"],
      [{ name: "\u{1F600}".repeat(201) }, "Nombre: hasta 200 caracteres"],
      [{ unit_code: "#NO-EXISTE" }, "Unidad #NO-EXISTE: no está en el catálogo"],
      [{ lost_reason: "Caro" }, "El motivo de pérdida va solo con una etapa de pérdida"],
      [{ agent_email: "admin@rioclaro.demo" }, "Asesor admin@rioclaro.demo: no es un miembro activo de la inmobiliaria"],
      [{ created_on: fut }, "Fecha de consulta: no puede ser futura"],
      [{ created_on: "10/01/2026", note: "n", note_on: "01/01/2026" }, "Fecha de la última nota: no puede ser anterior a la de la consulta"],
    ];
    const r = await post(SOLARI_ADMIN, { dry_run: true, rows: cases.map(([c]) => row(c)) });
    expect(r.data.rows.map((x) => x.messages)).toEqual(cases.map(([, m]) => [m]));
  });

  it("solo el admin importa y un cuerpo mal armado es 422", async () => {
    expect((await post(SOLARI_AGENT, { dry_run: true, rows: [row()] })).status).toBe(403);
    for (const body of [{ dry_run: true, rows: [] }, { rows: [row()] }, { dry_run: true, rows: [{ ...row(), columna: "x" }] }, { dry_run: true, rows: [{ name: ["x"] }] }]) {
      expect((await post(SOLARI_ADMIN, body)).status).toBe(422);
    }
  });
});

describe("módulo reports", () => {
  const summary = (user: string, date?: string) => call<DailySummary & { code?: string }>(user, "GET", `/reports/daily-summary${date ? `?date=${date}` : ""}`);
  const config = { enabled: true, send_time: "09:30", timezone: "America/Asuncion", recipient_ids: [SOLARI_ADMIN], stale_after_days: 5 };

  it("solo el admin lo ve; un asesor es 403 y una inmobiliaria sin el módulo, 404", async () => {
    expect((await summary(SOLARI_ADMIN)).status).toBe(200);
    expect((await summary(SOLARI_AGENT)).status).toBe(403);
    expect((await summary(RC_ADMIN)).status).toBe(404);
    expect((await call(null, "GET", "/reports/daily-summary")).status).toBe(401);
    for (const [method, path] of [["GET", "/modules/reports/daily-email"], ["PUT", "/modules/reports/daily-email"], ["POST", "/modules/reports/daily-email/test"]] as const) {
      expect((await call(SOLARI_AGENT, method, path, method === "PUT" ? config : undefined)).status).toBe(403);
      expect((await call(RC_ADMIN, method, path, method === "PUT" ? config : undefined)).status).toBe(404);
    }
  });

  it("con el módulo apagado es 404 también para el admin de la propia organización", async () => {
    db().organization_modules.find((m) => m.org_id === "org-solari" && m.key === "reports")!.enabled = false;
    expect((await summary(SOLARI_ADMIN)).status).toBe(404);
    expect((await call(SOLARI_ADMIN, "GET", "/modules/reports/daily-email")).status).toBe(404);
  });

  it("cuenta las consultas nuevas del día y las que siguen sin asesor", async () => {
    const before = (await summary(SOLARI_ADMIN)).data;
    const client = db().clients.find((c) => c.org_id === "org-solari")!;
    await call(SOLARI_ADMIN, "POST", "/leads", { client_id: client.id, channel: "instagram", operation: "compra", assigned_agent_id: SOLARI_AGENT });
    await call(SOLARI_ADMIN, "POST", "/leads", { client_id: client.id, channel: "instagram", operation: "compra" });
    const after = (await summary(SOLARI_ADMIN)).data;
    expect(after.totals.new_leads - before.totals.new_leads).toBe(2);
    expect(after.totals.new_unassigned - before.totals.new_unassigned).toBe(1);
    expect(after.totals.new_leads_by_channel.find((c) => c.key === "instagram")).toMatchObject({ name: "Instagram" });
    expect(after.by_agent.find((a) => a.agent.id === SOLARI_AGENT)!.new_leads - before.by_agent.find((a) => a.agent.id === SOLARI_AGENT)!.new_leads).toBe(1);
    expect(after.attention.never_contacted_leads - before.attention.never_contacted_leads).toBe(2);
  });

  it("las interacciones, ganadas y perdidas del día salen del historial, sin contar las de sistema", async () => {
    const stages = (await call<Stage[]>(SOLARI_ADMIN, "GET", "/stages")).data;
    const lost = stages.find((s) => s.kind === "lost")!;
    const won = stages.find((s) => s.kind === "won")!;
    const client = db().clients.find((c) => c.org_id === "org-solari")!;
    const mk = async () => (await call<Lead>(SOLARI_ADMIN, "POST", "/leads", { client_id: client.id, channel: "web", operation: "compra", assigned_agent_id: SOLARI_AGENT })).data;
    const [a, b] = [await mk(), await mk()];
    const before = (await summary(SOLARI_ADMIN)).data;
    const note = db().interaction_types.find((t) => t.org_id === "org-solari" && t.key === "llamada")!;
    await call(SOLARI_AGENT, "POST", `/leads/${a.id}/interactions`, { type_id: note.id, body: "Lo llamé" });
    await call(SOLARI_ADMIN, "PATCH", `/leads/${a.id}`, { stage_id: won.id });
    await call(SOLARI_ADMIN, "PATCH", `/leads/${b.id}`, { stage_id: lost.id, lost_reason: "Compró en otra inmobiliaria" });
    const d = (await summary(SOLARI_ADMIN)).data;
    expect(d.totals.interactions - before.totals.interactions).toBe(1);
    expect(d.totals.stage_changes - before.totals.stage_changes).toBe(2);
    expect(d.totals.won - before.totals.won).toBe(1);
    expect(d.totals.lost - before.totals.lost).toBe(1);
    expect(d.totals.lost_by_reason.find((r) => r.key === "Compró en otra inmobiliaria")?.count).toBe(1);
    const funnel = (id: string) => d.funnel.find((f) => f.stage.id === id)!.count;
    expect(funnel(won.id) - before.funnel.find((f) => f.stage.id === won.id)!.count).toBe(1);
    expect(funnel(lost.id) - before.funnel.find((f) => f.stage.id === lost.id)!.count).toBe(1);
  });

  it("un día pasado se calcula con lo que había al cierre de ese día", async () => {
    const lead = db().leads.find((l) => l.org_id === "org-solari")!;
    const day = lead.created_at.slice(0, 10);
    const r = await summary(SOLARI_ADMIN, day);
    expect(r.status).toBe(200);
    expect(r.data.date).toBe(day);
    // Nothing that came in after that day is in its funnel.
    const total = r.data.funnel.reduce((n, f) => n + f.count, 0);
    expect(total).toBeLessThanOrEqual(db().leads.filter((l) => l.org_id === "org-solari").length);
  });

  it("rechaza una fecha mal escrita, inexistente o futura", async () => {
    for (const date of ["ayer", "2026-13-01", "2026-02-30", "2999-01-01"]) expect((await summary(SOLARI_ADMIN, date)).status).toBe(422);
  });

  it("la configuración del mail arranca apagada y se guarda por organización", async () => {
    const first = await call<DailyEmailConfig>(SOLARI_ADMIN, "GET", "/modules/reports/daily-email");
    expect(first.data).toMatchObject({ enabled: false, send_time: "08:00", timezone: "America/Asuncion", recipient_ids: [], stale_after_days: 3 });
    const saved = await call<DailyEmailConfig>(SOLARI_ADMIN, "PUT", "/modules/reports/daily-email", config);
    expect(saved.status).toBe(200);
    expect((await call<DailyEmailConfig>(SOLARI_ADMIN, "GET", "/modules/reports/daily-email")).data).toEqual(config);
    expect((await summary(SOLARI_ADMIN)).data.attention.stale_after_days).toBe(5);
  });

  it("valida la configuración: hora, zona, días, y que los destinatarios sean admins activos de la organización", async () => {
    const put = (body: unknown) => call(SOLARI_ADMIN, "PUT", "/modules/reports/daily-email", body);
    for (const bad of [
      { ...config, send_time: "25:00" },
      { ...config, send_time: "8:00" },
      { ...config, timezone: "Marte/Olympus" },
      { ...config, stale_after_days: 0 },
      { ...config, stale_after_days: 31 },
      { ...config, stale_after_days: 2.5 },
      { ...config, enabled: "si" },
      { ...config, recipient_ids: [SOLARI_AGENT] }, // an agent is not a recipient
      { ...config, recipient_ids: [RC_ADMIN] }, // another organization's admin
      { ...config, recipient_ids: [SOLARI_ADMIN, SOLARI_ADMIN] },
      { ...config, recipient_ids: [] }, // enabled without anyone to send to
      { ...config, extra: 1 },
      { enabled: false },
    ]) {
      expect((await put(bad)).status, JSON.stringify(bad)).toBe(422);
    }
    expect((await put({ ...config, enabled: false, recipient_ids: [] })).status).toBe(200);
  });

  it("un destinatario que deja de ser admin activo se descarta al leer y no traba el guardado", async () => {
    const second = db().users.find((u) => u.org_id === "org-solari" && u.role === "agent")!;
    second.role = "admin";
    const two = { ...config, recipient_ids: [SOLARI_ADMIN, second.id] };
    expect((await call(SOLARI_ADMIN, "PUT", "/modules/reports/daily-email", two)).status).toBe(200);
    second.active = false;
    const read = await call<DailyEmailConfig>(SOLARI_ADMIN, "GET", "/modules/reports/daily-email");
    expect(read.data.recipient_ids).toEqual([SOLARI_ADMIN]);
    expect((await call(SOLARI_ADMIN, "PUT", "/modules/reports/daily-email", read.data)).status).toBe(200);
    // Same if the person stays but is now an agent.
    second.active = true;
    second.role = "agent";
    expect((await call<DailyEmailConfig>(SOLARI_ADMIN, "GET", "/modules/reports/daily-email")).data.recipient_ids).toEqual([SOLARI_ADMIN]);
  });

  it("si se va el único destinatario, el mail se lee apagado y se puede guardar de nuevo", async () => {
    const only = db().users.find((u) => u.org_id === "org-solari" && u.role === "agent")!;
    only.role = "admin";
    await call(SOLARI_ADMIN, "PUT", "/modules/reports/daily-email", { ...config, recipient_ids: [only.id] });
    only.active = false;
    const read = await call<DailyEmailConfig>(SOLARI_ADMIN, "GET", "/modules/reports/daily-email");
    expect(read.data).toMatchObject({ enabled: false, recipient_ids: [] });
    expect((await call(SOLARI_ADMIN, "PUT", "/modules/reports/daily-email", { ...read.data, send_time: "10:00" })).status).toBe(200);
  });

  it("los admins no figuran entre los asesores sin actividad", async () => {
    const d = (await summary(SOLARI_ADMIN)).data;
    expect(d.attention.inactive_agents.every((a) => a.role === "agent")).toBe(true);
    expect(d.by_agent.some((a) => a.agent.role === "admin")).toBe(true);
  });

  it("la zona por defecto sale del país de la organización", async () => {
    expect((await call<DailyEmailConfig>(SOLARI_ADMIN, "GET", "/modules/reports/daily-email")).data.timezone).toBe("America/Asuncion");
    db().organization_modules.push({ org_id: "org-rioclaro", key: "reports", enabled: true, config: {} });
    expect((await call<DailyEmailConfig>(RC_ADMIN, "GET", "/modules/reports/daily-email")).data.timezone).toBe("America/Argentina/Buenos_Aires");
  });

  it("el mail de prueba va solo a quien lo pide", async () => {
    const r = await call<{ sent_to: string }>(SOLARI_ADMIN, "POST", "/modules/reports/daily-email/test");
    expect(r.status).toBe(202);
    expect(r.data.sent_to).toBe("admin@solari.demo");
  });
});
