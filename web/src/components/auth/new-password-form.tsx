"use client";

import { useState, type FormEvent } from "react";

import { Button, ErrorBox, Field, Input } from "@/components/ui";
import { PASSWORD_MIN, checkNewPassword, savePassword } from "@/lib/auth";

/** Two boxes and a button: saves the new password of the signed-in user and calls `onDone`. */
export function NewPasswordForm({ submitLabel, onDone }: { submitLabel: string; onDone: () => void }) {
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    const problem = checkNewPassword(password, confirm);
    if (problem) return setError(problem);
    setBusy(true);
    setError(null);
    const r = await savePassword(password);
    setBusy(false);
    if (r.ok) onDone();
    else setError(r.message);
  }

  return (
    <form onSubmit={submit} className="space-y-4">
      <Field label="Contraseña nueva" hint={`Al menos ${PASSWORD_MIN} caracteres, con letras y números.`}>
        <Input type="password" autoComplete="new-password" required minLength={PASSWORD_MIN} value={password} onChange={(e) => setPassword(e.target.value)} />
      </Field>
      <Field label="Repetí la contraseña">
        <Input type="password" autoComplete="new-password" required value={confirm} onChange={(e) => setConfirm(e.target.value)} />
      </Field>
      {error && <ErrorBox>{error}</ErrorBox>}
      <Button type="submit" variant="primary" className="press w-full" disabled={busy}>
        {busy ? "Guardando…" : submitLabel}
      </Button>
    </form>
  );
}
