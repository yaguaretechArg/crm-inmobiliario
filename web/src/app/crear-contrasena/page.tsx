"use client";

import { useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { AuthCard } from "@/components/auth/auth-card";
import { NewPasswordForm } from "@/components/auth/new-password-form";
import { Spinner } from "@/components/ui";
import { passwordState, type PasswordState } from "@/lib/auth";

/**
 * Creating the password: where the first link takes whoever has none yet. Someone who already
 * has one gets here from the menu to change it. No session: back to the login.
 */
export default function CreatePasswordPage() {
  const router = useRouter();
  const qc = useQueryClient();
  const [state, setState] = useState<PasswordState | null>(null);

  useEffect(() => {
    passwordState()
      .catch((): PasswordState => "no_session")
      .then((s) => {
        setState(s);
        if (s === "no_session") router.replace("/ingresar");
      });
  }, [router]);

  if (!state || state === "no_session") return <Spinner />;
  const first = state === "needed";
  return (
    <AuthCard title={first ? "Creá tu contraseña" : "Cambiá tu contraseña"}>
      <p className="text-muted">
        {first ? "Con ella vas a poder entrar la próxima vez sin pedir un link al mail." : "Elegí una contraseña nueva para tu usuario."}
      </p>
      <NewPasswordForm
        submitLabel={first ? "Guardar y entrar" : "Guardar contraseña"}
        onDone={() => {
          qc.clear();
          router.replace("/leads");
        }}
      />
      {!first && (
        <Link className="block text-center text-small text-brand-text hover:underline" href="/leads">
          Volver
        </Link>
      )}
    </AuthCard>
  );
}
