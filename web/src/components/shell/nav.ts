import type { IconName } from "@/components/ui/icon";
import type { ModuleKey } from "@/lib/api/types";

export type NavItem = { label: string; icon: IconName; href: string; match: RegExp; module?: ModuleKey };

/** Core navigation, the same for every organization. */
export const CORE_NAV: NavItem[] = [
  { label: "Leads", icon: "leads", href: "/leads", match: /^\/leads/ },
  { label: "Clientes", icon: "users", href: "/clientes", match: /^\/clientes/ },
  { label: "Catálogo", icon: "building", href: "/catalogo", match: /^\/catalogo/ },
  { label: "Panel", icon: "chart", href: "/panel", match: /^\/panel/ },
];

/** Optional modules: shown only when the organization has them on (organization_modules). */
export const MODULE_NAV: NavItem[] = [{ label: "Aguavista", icon: "map", href: "/aguavista", match: /^\/aguavista/, module: "aguavista" }];

export function navFor(modules: ModuleKey[]): { core: NavItem[]; modules: NavItem[] } {
  const on = new Set(modules);
  return { core: CORE_NAV, modules: MODULE_NAV.filter((n) => n.module && on.has(n.module)) };
}
