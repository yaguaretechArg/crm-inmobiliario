"use client";

import { useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { Card, EmptyState, Spinner } from "@/components/ui";
import { DEMO_AUTH, passwordState } from "@/lib/auth";
import { supabase } from "@/lib/auth/supabase";

/** Supabase puts these in the fragment when the link cannot be used. */
function linkError(hash: string): string | null {
  const p = new URLSearchParams(hash.replace(/^#/, ""));
  return p.get("error_code") ?? p.get("error");
}

/**
 * Where the magic link lands. supabase-js reads the session from the URL fragment when the
 * client starts (implicit flow); this page waits for it and goes into the app.
 */
export default function AuthCallback() {
  const router = useRouter();
  const qc = useQueryClient();
  const [failed, setFailed] = useState<"expired" | "other" | null>(null);

  useEffect(() => {
    if (DEMO_AUTH) return router.replace("/ingresar");
    // Read it before supabase-js cleans the fragment.
    const err = linkError(window.location.hash);
    supabase()
      .auth.getSession()
      .then(({ data }) => {
        if (data.session) {
          qc.clear();
          // Whoever has no password yet creates one before using the app.
          passwordState()
            .catch(() => "set" as const)
            .then((s) => router.replace(s === "needed" ? "/crear-contrasena" : "/leads"));
        } else setFailed(err === "otp_expired" ? "expired" : "other");
      })
      .catch(() => setFailed("other"));
  }, [router, qc]);

  if (!failed) return <Spinner label="Entrando…" />;
  return (
    <main className="flex min-h-dvh items-center justify-center p-6">
      <Card className="w-full max-w-[420px]">
        <EmptyState
          title={failed === "expired" ? "El link venció o ya se usó" : "No pudimos abrir tu sesión"}
          action={
            <Link className="text-brand-text hover:underline" href="/ingresar">
              Pedir otro link
            </Link>
          }
        >
          Cada link sirve una sola vez y por una hora.
        </EmptyState>
      </Card>
    </main>
  );
}
