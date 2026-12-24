"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "./client";
import { chunk, mergeResults } from "@/lib/lead-import";
import type { AguavistaLot, Channel, ClientInput, ClientPatch, DailyEmailConfig, ImportLeadRow, Interaction, InteractionInput, LeadInput, LeadPatch, LeadProposalInput, MePatch, ModuleKey, Problem, UnitKind, UnitStatus } from "./types";

/** Data hooks over the typed client. Every call goes through the contract (openapi-v1.yaml). */

export class ApiError extends Error {
  constructor(public problem: Problem) {
    super(problem.title);
  }
}

async function unwrap<T>(p: Promise<{ data?: T; error?: unknown; response: Response }>): Promise<T> {
  const { data, error, response } = await p;
  if (error || !response.ok) {
    const prob = (error as Problem | undefined) ?? { title: "Algo salió mal", status: response.status };
    throw new ApiError(prob);
  }
  return data as T;
}

export const errorText = (e: unknown) => (e instanceof ApiError ? e.problem.title : "Algo salió mal. Probá de nuevo.");
export const isStatus = (e: unknown, status: number) => e instanceof ApiError && e.problem.status === status;
export const isCode = (e: unknown, code: string) => e instanceof ApiError && e.problem.code === code;

// ───────── session & organization ─────────

export const useMe = (enabled = true) =>
  useQuery({ queryKey: ["me"], queryFn: () => unwrap(api.GET("/me")), enabled, retry: false, staleTime: 5 * 60_000 });

/** The signed-in user edits their own name and photo; everything that shows them is refreshed. */
export function useUpdateMe() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: MePatch) => unwrap(api.PATCH("/me", { body })),
    onSuccess: (me) => {
      qc.setQueryData(["me"], me);
      for (const key of ["agents", "leads", "lead", "interactions", "avatar"]) qc.invalidateQueries({ queryKey: [key] });
    },
  });
}

export const usePublicBranding = (slug: string | null) =>
  useQuery({
    queryKey: ["branding", slug],
    queryFn: () => unwrap(api.GET("/public/organizations/{slug}/branding", { params: { path: { slug: slug! } } })),
    enabled: !!slug,
    retry: false,
  });

export const useHasModule = (key: ModuleKey) => {
  const me = useMe();
  return { loading: me.isLoading, enabled: !!me.data?.modules.some((m) => m.key === key) };
};

export const useStages = () => useQuery({ queryKey: ["stages"], queryFn: () => unwrap(api.GET("/stages")), staleTime: 5 * 60_000 });
export const useAgents = () => useQuery({ queryKey: ["agents"], queryFn: () => unwrap(api.GET("/agents")), staleTime: 5 * 60_000 });

// ───────── clients ─────────

export const useClients = (q: string) =>
  useQuery({ queryKey: ["clients", q], queryFn: () => unwrap(api.GET("/clients", { params: { query: q ? { q } : {} } })), placeholderData: (prev) => prev });

export const useClient = (id: string) =>
  useQuery({ queryKey: ["client", id], queryFn: () => unwrap(api.GET("/clients/{client_id}", { params: { path: { client_id: id } } })), retry: false, enabled: !!id });

/** Exact match by phone within the organization: the duplicate check of the new-lead form. */
export const useClientByPhone = (phone: string) =>
  useQuery({
    queryKey: ["clients", "phone", phone],
    queryFn: () => unwrap(api.GET("/clients", { params: { query: { phone } } })).then((rows) => rows[0] ?? null),
    enabled: phone.replace(/\D/g, "").length >= 6,
    staleTime: 30_000,
  });

export function useCreateClient() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: ClientInput) => unwrap(api.POST("/clients", { body })),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["clients"] }),
  });
}

export function useUpdateClient(id: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: ClientPatch) => unwrap(api.PATCH("/clients/{client_id}", { params: { path: { client_id: id } }, body })),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["clients"] });
      qc.invalidateQueries({ queryKey: ["client", id] });
      qc.invalidateQueries({ queryKey: ["leads"] });
    },
  });
}

// ───────── leads ─────────

export type LeadFilters = {
  stage_id?: string;
  agent_id?: string;
  channel?: Channel;
  development_id?: string;
  unit_id?: string;
  q?: string;
  /** Moment with zone, inclusive (e.g. 2026-12-01T00:00:00-03:00). */
  created_from?: string;
  /** Moment with zone, exclusive. */
  created_to?: string;
};

export const useLeads = (filters: LeadFilters) =>
  useQuery({
    queryKey: ["leads", filters],
    queryFn: () => unwrap(api.GET("/leads", { params: { query: filters } })),
    placeholderData: (prev) => prev,
  });

export const useLead = (id: string) =>
  useQuery({ queryKey: ["lead", id], queryFn: () => unwrap(api.GET("/leads/{lead_id}", { params: { path: { lead_id: id } } })), retry: false, enabled: !!id });

export function useUpdateLead() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, patch }: { id: string; patch: LeadPatch }) => unwrap(api.PATCH("/leads/{lead_id}", { params: { path: { lead_id: id } }, body: patch })),
    onSuccess: (lead) => {
      qc.setQueryData(["lead", lead.id], lead);
      qc.invalidateQueries({ queryKey: ["leads"] });
      qc.invalidateQueries({ queryKey: ["client", lead.client.id] });
      qc.invalidateQueries({ queryKey: ["clients"] });
      // A stage change is logged as an interaction.
      qc.invalidateQueries({ queryKey: ["interactions"] });
    },
  });
}

export function useCreateLead() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: LeadInput) => unwrap(api.POST("/leads", { body })),
    onSuccess: (lead) => {
      qc.setQueryData(["lead", lead.id], lead);
      qc.invalidateQueries({ queryKey: ["leads"] });
      qc.invalidateQueries({ queryKey: ["clients"] });
      qc.invalidateQueries({ queryKey: ["client", lead.client.id] });
      qc.invalidateQueries({ queryKey: ["aguavista", "lots"] });
    },
  });
}

// ───────── module: ai_assistant ─────────

/** Asks the assistant to read a pasted or dictated text. It only proposes: nothing is saved. */
export const useLeadProposal = () => useMutation({ mutationFn: (body: LeadProposalInput) => unwrap(api.POST("/ai/lead-proposals", { body })) });

// ───────── module: reports ─────────

export const useDailyEmailConfig = () =>
  useQuery({ queryKey: ["reports", "daily-email"], queryFn: () => unwrap(api.GET("/modules/reports/daily-email")), retry: false });

export function useUpdateDailyEmailConfig() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: DailyEmailConfig) => unwrap(api.PUT("/modules/reports/daily-email", { body })),
    onSuccess: (saved) => qc.setQueryData(["reports", "daily-email"], saved),
  });
}

/** Sends today's email only to the person who asks, whatever the schedule says. */
export const useSendDailyEmailTest = () => useMutation({ mutationFn: () => unwrap(api.POST("/modules/reports/daily-email/test")) });

// ───────── interactions ─────────

export const useInteractionTypes = () =>
  useQuery({ queryKey: ["interaction-types"], queryFn: () => unwrap(api.GET("/interaction-types")), staleTime: 10 * 60_000 });

export const useLeadInteractions = (leadId: string) =>
  useQuery({
    queryKey: ["interactions", "lead", leadId],
    queryFn: () => unwrap(api.GET("/leads/{lead_id}/interactions", { params: { path: { lead_id: leadId } } })),
    enabled: !!leadId,
  });

export const useClientInteractions = (clientId: string) =>
  useQuery({
    queryKey: ["interactions", "client", clientId],
    queryFn: () => unwrap(api.GET("/clients/{client_id}/interactions", { params: { path: { client_id: clientId } } })),
    enabled: !!clientId,
  });

export function useCreateInteraction(leadId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: InteractionInput) => unwrap(api.POST("/leads/{lead_id}/interactions", { params: { path: { lead_id: leadId } }, body })),
    onSuccess: (it: Interaction) => {
      qc.setQueryData<Interaction[]>(["interactions", "lead", leadId], (prev) => (prev ? [it, ...prev].sort((a, b) => b.occurred_at.localeCompare(a.occurred_at)) : prev));
      qc.invalidateQueries({ queryKey: ["lead", leadId] });
      qc.invalidateQueries({ queryKey: ["leads"] });
      qc.invalidateQueries({ queryKey: ["interactions", "client"] });
      qc.invalidateQueries({ queryKey: ["clients"] });
    },
  });
}

/** Logs an interaction on a lead that may have just been created (the lead id comes with the call). */
export function useLogInteraction() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ leadId, body }: { leadId: string; body: InteractionInput }) =>
      unwrap(api.POST("/leads/{lead_id}/interactions", { params: { path: { lead_id: leadId } }, body })),
    onSuccess: (_it, { leadId }) => {
      qc.invalidateQueries({ queryKey: ["interactions", "lead", leadId] });
      qc.invalidateQueries({ queryKey: ["lead", leadId] });
      qc.invalidateQueries({ queryKey: ["leads"] });
      qc.invalidateQueries({ queryKey: ["interactions", "client"] });
      qc.invalidateQueries({ queryKey: ["clients"] });
    },
  });
}

// ───────── catalog ─────────

export const useDevelopments = (q: string) =>
  useQuery({ queryKey: ["developments", q], queryFn: () => unwrap(api.GET("/developments", { params: { query: q ? { q } : {} } })), placeholderData: (prev) => prev });

export const useDevelopment = (id: string) =>
  useQuery({ queryKey: ["development", id], queryFn: () => unwrap(api.GET("/developments/{development_id}", { params: { path: { development_id: id } } })), retry: false, enabled: !!id });

export type UnitFilters = { development_id?: string; kind?: UnitKind; status?: UnitStatus; operation?: "venta" | "alquiler"; q?: string };

export const useUnits = (filters: UnitFilters, enabled = true) =>
  useQuery({ queryKey: ["units", filters], queryFn: () => unwrap(api.GET("/units", { params: { query: filters } })), enabled, placeholderData: (prev) => prev });

export const useUnit = (id: string) =>
  useQuery({ queryKey: ["unit", id], queryFn: () => unwrap(api.GET("/units/{unit_id}", { params: { path: { unit_id: id } } })), retry: false, enabled: !!id });

// ───────── module: aguavista ─────────

export const useAguavistaPlan = (enabled = true) =>
  useQuery({ queryKey: ["aguavista", "plan"], queryFn: () => unwrap(api.GET("/modules/aguavista/plan")), enabled, staleTime: 10 * 60_000 });

export const useAguavistaLots = (enabled = true) =>
  useQuery({ queryKey: ["aguavista", "lots"], queryFn: () => unwrap(api.GET("/modules/aguavista/lots")), enabled });

export function useUpdateAguavistaLot() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ unitId, status }: { unitId: string; status: UnitStatus }) =>
      unwrap(api.PATCH("/modules/aguavista/lots/{unit_id}", { params: { path: { unit_id: unitId } }, body: { status } })),
    onSuccess: (lot) => {
      qc.setQueryData<AguavistaLot[]>(["aguavista", "lots"], (prev) => prev?.map((l) => (l.unit_id === lot.unit_id ? lot : l)));
      qc.invalidateQueries({ queryKey: ["units"] });
      qc.invalidateQueries({ queryKey: ["unit", lot.unit_id] });
      qc.invalidateQueries({ queryKey: ["development"] });
    },
  });
}

// ───────── import ─────────

/**
 * Sends the rows of the import sheet. More than 1000 rows go in several requests, one after the other
 * (a second one must see what the first imported). A real import refreshes everything it may have touched.
 */
export function useImportLeads() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async ({ rows, dryRun }: { rows: ImportLeadRow[]; dryRun: boolean }) => {
      const parts = [];
      for (const part of chunk(rows)) parts.push(await unwrap(api.POST("/imports/leads", { body: { dry_run: dryRun, rows: part } })));
      return mergeResults(parts);
    },
    onSettled: (_data, _error, vars) => {
      if (vars.dryRun) return;
      for (const key of ["leads", "clients", "client", "interactions"]) qc.invalidateQueries({ queryKey: [key] });
    },
  });
}
