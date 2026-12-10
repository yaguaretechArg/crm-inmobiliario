"use client";

import { useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { AuthCard } from "@/components/auth/auth-card";
import { NewPasswordForm } from "@/components/auth/new-password-form";
import { Spinner } from "@/components/ui";
import { DEMO_AUTH } from "@/lib/auth";
import { supabase } from "@/lib/auth/supabase";

/** Supabase puts these in the fragment when the link cannot be used. */
function linkError(hash: string): string | null {
  const p = new URLSearchParams(hash.replace(/^#/, ""));
  return p.get("error_code") ?? p.get("error");
}

/**
 * Where the reset link from the email lands. supabase-js opens the session from the URL fragment
 * (implicit flow) when the client starts; with it, the person picks a new password.
 */
export default function ResetPasswordPage() {
  const router = useRouter();
  const qc = useQueryClient();
  const [state, setState] = useState<"loading" | "ready" | "expired" | "other">("loading");

  useEffect(() => {
    if (DEMO_AUTH) return setState("other");
    // Read it before supabase-js cleans the fragment.
    const err = linkError(window.location.hash);
    supabase()
      .auth.getSession()
      .then(({ data }) => setState(data.session ? "ready" : err === "otp_expired" ? "expired" : "other"))
      .catch(() => setState("other"));
  }, []);

  if (state === "loading") return <Spinner label="Abriendo el link…" />;
  if (state !== "ready")
    return (
      <AuthCard title={state === "expired" ? "El link venció o ya se usó" : "No pudimos abrir el link"}>
        <p className="text-muted">
          {DEMO_AUTH ? "En el modo demo no hay contraseñas que restablecer." : "Cada link sirve una sola vez y por una hora. Pedí otro desde el ingreso."}
        </p>
        <Link className="block text-brand-text hover:underline" href="/ingresar">
          Volver al ingreso
        </Link>
      </AuthCard>
    );
  return (
    <AuthCard title="Elegí tu contraseña nueva">
      <NewPasswordForm
        submitLabel="Guardar y entrar"
        onDone={() => {
          qc.clear();
          router.replace("/leads");
        }}
      />
    </AuthCard>
  );
}
