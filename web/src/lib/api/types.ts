import type { components } from "./schema";

/** Aliases over the types generated from docs/api/openapi-v1.yaml (`pnpm api:types`). */
type S = components["schemas"];

export type Problem = S["Problem"];
export type Role = S["Role"];
export type Channel = S["Channel"];
export type Operation = S["Operation"];
export type CreatedVia = S["CreatedVia"];
export type UnitKind = S["UnitKind"];
export type UnitStatus = S["UnitStatus"];
export type ModuleKey = S["ModuleKey"];
export type Branding = S["Branding"];
export type PublicBranding = S["PublicBranding"];
export type Organization = S["Organization"];
export type ActiveModule = S["ActiveModule"];
export type Me = S["Me"];
export type Stage = S["Stage"];
export type Agent = S["Agent"];
export type ClientInput = S["ClientInput"];
export type ClientPatch = S["ClientPatch"];
export type Client = S["Client"];
export type ClientSummary = S["ClientSummary"];
export type ClientDetail = S["ClientDetail"];
export type PropertyRef = S["PropertyRef"];
export type LeadInput = S["LeadInput"];
export type LeadPatch = S["LeadPatch"];
export type MePatch = S["MePatch"];
export type Lead = S["Lead"];
export type Development = S["Development"];
export type DevelopmentDetail = S["DevelopmentDetail"];
export type Unit = S["Unit"];
export type AguavistaPlan = S["AguavistaPlan"];
export type AguavistaLot = S["AguavistaLot"];
export type InteractionFields = S["InteractionFields"];
export type InteractionType = S["InteractionType"];
export type InteractionInput = S["InteractionInput"];
export type Interaction = S["Interaction"];
