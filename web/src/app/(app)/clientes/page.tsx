"use client";

import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useDeferredValue } from "react";

import { Button, Card, EmptyState, ErrorBox, Input, PageHeader, Pill, Spinner } from "@/components/ui";
import { Icon } from "@/components/ui/icon";
import { errorText, useClients } from "@/lib/api/queries";
import { ago } from "@/lib/format";

const PAGE_SIZE = 25;

/** The search and the page live in the URL, so "back" from a client returns to the same place. */
function ClientsPage() {
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const q = params.get("q") ?? "";
  const page = Math.max(0, (Number(params.get("pagina")) || 1) - 1);
  const setView = (next: { q?: string; page?: number }) => {
    const p = new URLSearchParams();
    const nq = next.q ?? q;
    const np = next.page ?? page;
    if (nq) p.set("q", nq);
    if (np > 0) p.set("pagina", String(np + 1));
    const qs = p.toString();
    router.replace(`${pathname}${qs ? `?${qs}` : ""}`, { scroll: false });
  };
  const goTo = (n: number) => {
    setView({ page: n });
    // The buttons are below the list: bring the new page into view from its first row.
    window.scrollTo({ top: 0 });
  };

  const deferred = useDeferredValue(q.trim());
  const clients = useClients(deferred);
  const rows = clients.data ?? [];
  const pages = Math.max(1, Math.ceil(rows.length / PAGE_SIZE));
  // Keep the page in range when a search narrows the list.
  const current = Math.min(page, pages - 1);
  const visible = rows.slice(current * PAGE_SIZE, (current + 1) * PAGE_SIZE);

  return (
    <div className="space-y-5">
      <PageHeader title="Clientes" subtitle="Cada cliente reúne todos sus leads e historial." />

      <div className="relative max-w-md">
        <Icon name="search" className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-faint" />
        <Input aria-label="Buscar clientes" placeholder="Buscar por nombre, teléfono o email" className="pl-8" value={q} onChange={(e) => setView({ q: e.target.value, page: 0 })} />
      </div>

      {clients.error ? (
        <ErrorBox>{errorText(clients.error)}</ErrorBox>
      ) : !clients.data ? (
        <Spinner />
      ) : clients.data.length === 0 ? (
        <Card>
          <EmptyState title={deferred ? "No encontramos clientes" : "Todavía no hay clientes"}>{deferred ? "Probá con otro nombre o teléfono." : "Los clientes se crean al cargar un lead."}</EmptyState>
        </Card>
      ) : (
        <>
          {/* Phones: one row per client; the phone number is a tap away inside the record. */}
          <Card className="md:hidden">
            <ul>
              {visible.map((c) => (
                <li key={c.id} className="border-b border-rule last:border-0">
                  <Link href={`/clientes/${c.id}`} className="block space-y-0.5 px-4 py-3 active:bg-raised">
                    <span className="flex items-start justify-between gap-2">
                      <span className="min-w-0 truncate font-medium">{c.name}</span>
                      {c.open_lead_count > 0 && <Pill tone="brand">{c.open_lead_count} abiertos</Pill>}
                    </span>
                    <span className="block text-small text-muted">
                      {c.phone} · {c.lead_count} {c.lead_count === 1 ? "lead" : "leads"} · {ago(c.last_activity_at)}
                    </span>
                  </Link>
                </li>
              ))}
            </ul>
          </Card>
          <Card className="hidden overflow-x-auto md:block">
            <table className="w-full min-w-[620px] text-left text-[13.5px]">
              <thead className="border-b border-rule text-small text-muted">
                <tr>
                  <th className="px-4 py-2.5 font-medium">Cliente</th>
                  <th className="px-3 py-2.5 font-medium">Teléfono</th>
                  <th className="px-3 py-2.5 font-medium">Leads</th>
                  <th className="px-3 py-2.5 font-medium">Última actividad</th>
                </tr>
              </thead>
              <tbody>
                {visible.map((c) => (
                  <tr key={c.id} className="border-b border-rule last:border-0 hover:bg-raised">
                    <td className="px-4 py-2.5">
                      <Link href={`/clientes/${c.id}`} className="font-medium hover:underline">
                        {c.name}
                      </Link>
                      {c.email && <div className="text-small text-muted">{c.email}</div>}
                    </td>
                    <td className="px-3 py-2.5">{c.phone}</td>
                    <td className="px-3 py-2.5">
                      <span className="flex items-center gap-2">
                        {c.lead_count}
                        {c.open_lead_count > 0 && <Pill tone="brand">{c.open_lead_count} abiertos</Pill>}
                      </span>
                    </td>
                    <td className="px-3 py-2.5 text-muted">{ago(c.last_activity_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Card>
          {pages > 1 && (
            <nav aria-label="Páginas de clientes" className="flex items-center justify-between gap-3 text-small text-muted">
              <span>
                {current * PAGE_SIZE + 1}–{Math.min((current + 1) * PAGE_SIZE, rows.length)} de {rows.length} clientes
              </span>
              <span className="flex gap-2">
                <Button variant="secondary" disabled={current === 0} onClick={() => goTo(current - 1)}>
                  Anterior
                </Button>
                <Button variant="secondary" disabled={current >= pages - 1} onClick={() => goTo(current + 1)}>
                  Siguiente
                </Button>
              </span>
            </nav>
          )}
        </>
      )}
    </div>
  );
}

export default function Page() {
  return (
    <Suspense fallback={<Spinner />}>
      <ClientsPage />
    </Suspense>
  );
}
