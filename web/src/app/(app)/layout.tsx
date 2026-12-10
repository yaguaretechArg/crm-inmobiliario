"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useEffect, useState, type ReactNode } from "react";

import { AppShell } from "@/components/shell/app-shell";
import { Button, Card, EmptyState, ErrorBox, Spinner } from "@/components/ui";
import { errorText, isCode, isStatus, useMe } from "@/lib/api/queries";
import { passwordState, signOut } from "@/lib/auth";
import { getAccessToken } from "@/lib/auth/session";
import { applyBrand } from "@/lib/tenant/theme";

/** Signed-in area: needs a session; the organization and its brand come from /me. */
export default function AppLayout({ children }: { children: ReactNode }) {
  const router = useRouter();
  const qc = useQueryClient();
  const [hasToken, setHasToken] = useState<boolean | null>(null);

  useEffect(() => {
    let cancelled = false;
    getAccessToken()
      .catch(() => null)
      .then((t) => {
        if (cancelled) return;
        setHasToken(!!t);
        if (!t) router.replace("/ingresar");
      });
    return () => {
      cancelled = true;
    };
  }, [router]);

  const me = useMe(hasToken === true);

  // A session without a password (first link, invitation) goes through "Creá tu contraseña" first.
  useEffect(() => {
    if (hasToken !== true) return;
    passwordState()
      .then((s) => s === "needed" && router.replace("/crear-contrasena"))
      .catch(() => {});
  }, [hasToken, router]);

  useEffect(() => {
    if (me.error && isStatus(me.error, 401)) signOut().finally(() => router.replace("/ingresar"));
  }, [me.error, router]);

  useEffect(() => {
    if (me.data) applyBrand(me.data.organization.branding);
  }, [me.data]);

  // Signed in, but not a member of any agency (left it, or Yaguaretech staff): sending them
  // back to the login would loop, so say it and let them sign out.
  if (me.error && isCode(me.error, "no_membership"))
    return (
      <main className="flex min-h-dvh items-center justify-center p-6">
        <Card className="w-full max-w-[420px]">
          <EmptyState
            title="Tu usuario no tiene una inmobiliaria asignada"
            action={
              <Button
                onClick={async () => {
                  await signOut();
                  qc.clear();
                  router.replace("/ingresar");
                }}
              >
                Salir
              </Button>
            }
          >
            Pedile al admin de tu inmobiliaria que te dé acceso.
          </EmptyState>
        </Card>
      </main>
    );
  if (me.error && !isStatus(me.error, 401))
    return (
      <div className="p-6">
        <ErrorBox>{errorText(me.error)}</ErrorBox>
      </div>
    );
  if (!me.data) return <Spinner />;
  return <AppShell me={me.data}>{children}</AppShell>;
}
