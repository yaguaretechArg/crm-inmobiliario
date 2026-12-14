"use client";

import * as M from "@radix-ui/react-dropdown-menu";
import { useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";

import { UserAvatar } from "@/components/ui/user-avatar";
import { Icon } from "@/components/ui/icon";
import type { Me } from "@/lib/api/types";
import { DEMO_AUTH, signOut } from "@/lib/auth";
import { cn } from "@/lib/format";

import { LATER_NAV, navFor, type NavItem } from "./nav";

const ROLE: Record<string, string> = { admin: "Admin", agent: "Asesor" };

function NavLink({ item, active, onNavigate }: { item: NavItem; active: boolean; onNavigate: () => void }) {
  return (
    <Link
      href={item.href}
      onClick={onNavigate}
      data-active={active || undefined}
      aria-current={active ? "page" : undefined}
      className={cn(
        "group/nav relative z-10 flex h-9 items-center gap-2.5 rounded-control px-2.5 text-[13.5px] transition-colors duration-200",
        active ? "font-medium text-brand-ink" : "text-[var(--nav-text)] hover:bg-[var(--nav-hover)] hover:text-[var(--nav-strong)]",
      )}
    >
      <Icon name={item.icon} className={cn("transition-transform duration-200 ease-[var(--ease-out)]", !active && "group-hover/nav:translate-x-0.5")} />
      {item.label}
    </Link>
  );
}

/**
 * Core and module navigation with one brand pill that slides to the active item, so a
 * route change reads as moving from one place to another.
 */
function NavGroups({ nav, pathname, onNavigate }: { nav: ReturnType<typeof navFor>; pathname: string; onNavigate: () => void }) {
  const box = useRef<HTMLDivElement>(null);
  const [pill, setPill] = useState<{ y: number; h: number; ready: boolean } | null>(null);

  useLayoutEffect(() => {
    const el = box.current?.querySelector<HTMLElement>("[data-active]");
    if (!box.current || !el) return setPill(null);
    const top = el.getBoundingClientRect().top - box.current.getBoundingClientRect().top;
    // First placement without travel; later ones slide.
    setPill((p) => ({ y: top, h: el.offsetHeight, ready: p !== null }));
  }, [pathname]);

  return (
    <div ref={box} className="relative flex flex-col gap-4">
      {pill && (
        <span
          aria-hidden
          className={cn("absolute inset-x-0 top-0 rounded-control bg-brand", pill.ready && "transition-transform duration-[380ms] ease-[var(--ease-out)]")}
          style={{ height: pill.h, transform: `translateY(${pill.y}px)` }}
        />
      )}
      <nav aria-label="Principal" className="flex flex-col gap-0.5">
        {nav.core.map((item) => (
          <NavLink key={item.href} item={item} active={item.match.test(pathname)} onNavigate={onNavigate} />
        ))}
      </nav>

      {nav.modules.length > 0 && (
        <div>
          <p className="mb-1 px-2.5 text-[11.5px] font-medium uppercase tracking-wide text-[var(--nav-text)] opacity-80">Herramientas</p>
          <nav aria-label="Herramientas" className="flex flex-col gap-0.5">
            {nav.modules.map((item) => (
              <NavLink key={item.href} item={item} active={item.match.test(pathname)} onNavigate={onNavigate} />
            ))}
          </nav>
        </div>
      )}
    </div>
  );
}

export function AppShell({ me, children }: { me: Me; children: ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);
  const nav = navFor(me.modules.map((m) => m.key));
  const brand = me.organization.branding;
  const dark = brand.nav_style === "dark";
  const logo = dark ? brand.logo_on_dark_url : brand.logo_url;

  useEffect(() => setOpen(false), [pathname]);

  const logout = async () => {
    await signOut();
    qc.clear();
    router.replace(`/ingresar?org=${me.organization.slug}`);
  };

  const sidebar = (
    <div className="flex h-full flex-col gap-4 p-3">
      <div className="flex items-center gap-2.5 px-1.5 pt-1">
        {logo ? (
          // eslint-disable-next-line @next/next/no-img-element
          <img src={logo} alt={brand.display_name} className="h-9 w-auto max-w-[150px] object-contain" />
        ) : (
          <span aria-hidden className="flex size-8 items-center justify-center rounded-[8px] bg-brand font-semibold text-brand-ink">
            {brand.display_name.slice(0, 1)}
          </span>
        )}
        {!logo && (
          <div className="min-w-0">
            <p className="truncate font-semibold text-[var(--nav-strong)]">{brand.display_name}</p>
            <p className="truncate text-small text-[var(--nav-text)]">{me.organization.name}</p>
          </div>
        )}
      </div>

      <NavGroups nav={nav} pathname={pathname} onNavigate={() => setOpen(false)} />

      <div>
        <p className="mb-1 px-2.5 text-[11.5px] font-medium uppercase tracking-wide text-[var(--nav-text)] opacity-80">Próximamente</p>
        {LATER_NAV.map((n) => (
          <div key={n.label} className="flex h-9 items-center gap-2.5 px-2.5 text-[13.5px] text-[var(--nav-text)] opacity-60" title={n.when}>
            <Icon name={n.icon} />
            {n.label}
            <span className="ml-auto text-[11px]">{n.when}</span>
          </div>
        ))}
      </div>

      <div className="mt-auto space-y-2">
        <p className="px-2.5 text-[10.5px] text-[var(--nav-text)] opacity-70">powered by Yaguaretech</p>
        <M.Root>
          <M.Trigger className="flex w-full items-center gap-2.5 rounded-control p-1.5 text-left hover:bg-[var(--nav-hover)]">
            <UserAvatar person={me.user} />
            <span className="min-w-0">
              <span className="block truncate text-[13.5px] font-medium text-[var(--nav-strong)]">{me.user.name}</span>
              <span className="block truncate text-small text-[var(--nav-text)]">{ROLE[me.user.role]}</span>
            </span>
          </M.Trigger>
          <M.Portal>
            <M.Content side="top" align="start" sideOffset={6} className="menu-in z-50 min-w-[200px] rounded-control border border-border bg-surface p-1 shadow-lg">
              <div className="px-2 py-1.5 text-small text-muted">{me.user.email}</div>
              <M.Item onSelect={() => router.push("/perfil")} className="flex cursor-pointer items-center gap-2 rounded-[5px] px-2 py-1.5 text-[13.5px] outline-none data-[highlighted]:bg-active">
                <Icon name="user" /> Mi perfil
              </M.Item>
              {!DEMO_AUTH && (
                <M.Item onSelect={() => router.push("/crear-contrasena")} className="flex cursor-pointer items-center gap-2 rounded-[5px] px-2 py-1.5 text-[13.5px] outline-none data-[highlighted]:bg-active">
                  <Icon name="lock" /> Cambiar contraseña
                </M.Item>
              )}
              <M.Item onSelect={logout} className="flex cursor-pointer items-center gap-2 rounded-[5px] px-2 py-1.5 text-[13.5px] outline-none data-[highlighted]:bg-active">
                <Icon name="logout" /> {DEMO_AUTH ? "Salir (cambiar de usuario)" : "Salir"}
              </M.Item>
            </M.Content>
          </M.Portal>
        </M.Root>
      </div>
    </div>
  );

  return (
    <div data-nav={dark ? "dark" : "light"} className="min-h-dvh md:pl-[var(--sidebar-width)]">
      <aside className="fixed inset-y-0 left-0 hidden w-[var(--sidebar-width)] border-r border-[var(--nav-border)] bg-[var(--nav-bg)] md:block">{sidebar}</aside>

      <header className="sticky top-0 z-30 flex h-12 items-center gap-2 border-b border-[var(--nav-border)] bg-[var(--nav-bg)] px-3 text-[var(--nav-strong)] md:hidden">
        <button type="button" aria-label="Abrir menú" onClick={() => setOpen(true)} className="-ml-1 grid size-10 place-items-center rounded-control hover:bg-[var(--nav-hover)]">
          <Icon name="menu" size={20} />
        </button>
        {logo ? (
          // eslint-disable-next-line @next/next/no-img-element
          <img src={logo} alt={brand.display_name} className="h-7 w-auto" />
        ) : (
          <span className="font-semibold">{brand.display_name}</span>
        )}
      </header>

      {open && (
        <div className="fixed inset-0 z-40 md:hidden" role="dialog" aria-modal aria-label="Menú">
          <button type="button" aria-label="Cerrar menú" className="anim-fade absolute inset-0 bg-black/40" onClick={() => setOpen(false)} />
          <aside className="drawer-in absolute inset-y-0 left-0 w-[min(280px,85vw)] bg-[var(--nav-bg)] shadow-xl">{sidebar}</aside>
        </div>
      )}

      <main className="mx-auto w-full max-w-[1280px] px-4 py-5 md:px-7 md:py-7">{children}</main>
    </div>
  );
}
