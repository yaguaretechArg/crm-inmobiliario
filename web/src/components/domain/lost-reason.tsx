"use client";

import { useEffect, useRef, useState } from "react";

import { Button, Field, Textarea } from "@/components/ui";

const MAX = 500;

/**
 * Asks why a lead is being closed as lost. The reason is optional: leaving it empty still
 * moves the lead. Closing the dialog any other way cancels the move.
 */
export function LostReasonDialog({ clientName, onConfirm, onCancel }: { clientName: string; onConfirm: (reason: string | null) => void; onCancel: () => void }) {
  const ref = useRef<HTMLDialogElement>(null);
  const [text, setText] = useState("");

  useEffect(() => {
    const d = ref.current;
    if (d && !d.open) d.showModal();
  }, []);

  const reason = text.trim();

  return (
    <dialog
      ref={ref}
      onCancel={(e) => {
        e.preventDefault();
        onCancel();
      }}
      onClick={(e) => {
        if (e.target === ref.current) onCancel();
      }}
      className="m-auto w-[min(440px,92vw)] rounded-card border border-border bg-surface p-0 text-body backdrop:bg-black/50"
    >
      <form
        method="dialog"
        className="space-y-4 p-5"
        onSubmit={(e) => {
          e.preventDefault();
          onConfirm(reason || null);
        }}
      >
        <div>
          <h2 className="text-[17px] font-semibold">Pasar a Perdido</h2>
          <p className="mt-1 text-small text-muted">{clientName} sale del recorrido. Si querés, dejá el motivo para acordarte después.</p>
        </div>
        <Field label="Motivo (opcional)" hint={`${reason.length}/${MAX}`}>
          <Textarea rows={3} maxLength={MAX} value={text} onChange={(e) => setText(e.target.value)} placeholder="Por ejemplo: compró en otra inmobiliaria" autoFocus />
        </Field>
        <div className="flex justify-end gap-2">
          <Button type="button" onClick={onCancel}>
            Cancelar
          </Button>
          <Button type="submit" variant="primary">
            Pasar a Perdido
          </Button>
        </div>
      </form>
    </dialog>
  );
}
