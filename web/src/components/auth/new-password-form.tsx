"use client";

import { useState, type FormEvent } from "react";

import { Button, ErrorBox, Field, Input } from "@/components/ui";
import { PASSWORD_MIN, checkNewPassword, savePassword, sendPasswordCode } from "@/lib/auth";

/** Two boxes and a button: saves the new password of the signed-in user and calls `onDone`. */
export function NewPasswordForm({ submitLabel, onDone }: { submitLabel: string; onDone: () => void }) {
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [askCode, setAskCode] = useState(false);
  const [code, setCode] = useState("");
  const [info, setInfo] = useState<string | null>(null);

  async function resend() {
    setBusy(true);
    const r = await sendPasswordCode();
    setBusy(false);
    if (r.ok) {
      setError(null);
      setInfo("Te mandamos un código nuevo por mail.");
    } else setError(r.message);
  }

  async function submit(e: FormEvent) {
    e.preventDefault();
    const problem = checkNewPassword(password, confirm);
    if (problem) return setError(problem);
    setBusy(true);
    setError(null);
    setInfo(null);
    const r = await savePassword(password, askCode ? code : undefined);
    if (!r.ok && r.needsCode && !askCode) {
      // First time: the server wants a code, so mail it and show the box.
      const sent = await sendPasswordCode();
      setBusy(false);
      if (!sent.ok) return setError(sent.message);
      setAskCode(true);
      return setInfo("Te mandamos un código por mail. Escribilo acá para guardar la contraseña.");
    }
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
      {askCode && (
        <Field label="Código del mail" hint="Revisá tu casilla; el código vence en unos minutos.">
          <Input inputMode="numeric" autoComplete="one-time-code" required value={code} onChange={(e) => setCode(e.target.value)} />
        </Field>
      )}
      {info && <p className="text-small text-muted">{info}</p>}
      {error && <ErrorBox>{error}</ErrorBox>}
      <Button type="submit" variant="primary" className="press w-full" disabled={busy}>
        {busy ? "Guardando…" : submitLabel}
      </Button>
      {askCode && (
        <button type="button" className="w-full text-sm underline" onClick={resend} disabled={busy}>
          Mandame otro código
        </button>
      )}
    </form>
  );
}
