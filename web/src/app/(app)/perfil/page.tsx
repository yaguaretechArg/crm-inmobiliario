"use client";

import { useEffect, useRef, useState } from "react";

import { Avatar, Button, Card, CardHeader, ErrorBox, Field, Input, PageHeader, Spinner } from "@/components/ui";
import { errorText, useMe, useUpdateMe } from "@/lib/api/queries";
import { useAvatarUrl } from "@/lib/avatar-urls";
import { AVATAR_TYPES, avatarProblem, removeAvatar, uploadAvatar } from "@/lib/avatars";
import { cropToFile, squareCrop } from "@/lib/crop";

const ROLE: Record<string, string> = { admin: "Admin", agent: "Asesor" };
const PREVIEW = 160;

/** A chosen photo, shown in a square window the person can zoom and move before saving. */
function Cropper({ src, image, zoom, x, y, onZoom, onX, onY }: { src: string; image: HTMLImageElement; zoom: number; x: number; y: number; onZoom: (v: number) => void; onX: (v: number) => void; onY: (v: number) => void }) {
  const c = squareCrop(image.naturalWidth, image.naturalHeight, zoom, x, y);
  const scale = PREVIEW / c.side;
  return (
    <div className="flex flex-wrap items-start gap-5">
      <div className="relative flex-none overflow-hidden rounded-full border border-border bg-raised" style={{ width: PREVIEW, height: PREVIEW }} aria-label="Vista previa de la foto">
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img
          src={src}
          alt=""
          draggable={false}
          className="absolute max-w-none"
          style={{ width: image.naturalWidth * scale, height: image.naturalHeight * scale, left: -c.sx * scale, top: -c.sy * scale }}
        />
      </div>
      <div className="grid min-w-[220px] flex-1 gap-3 text-body text-muted">
        <label className="grid gap-1">
          Acercar
          <input type="range" min={1} max={4} step={0.05} value={zoom} onChange={(e) => onZoom(Number(e.target.value))} className="accent-[var(--brand)]" />
        </label>
        <label className="grid gap-1">
          Mover a los costados
          <input type="range" min={-1} max={1} step={0.02} value={x} onChange={(e) => onX(Number(e.target.value))} className="accent-[var(--brand)]" />
        </label>
        <label className="grid gap-1">
          Mover arriba y abajo
          <input type="range" min={-1} max={1} step={0.02} value={y} onChange={(e) => onY(Number(e.target.value))} className="accent-[var(--brand)]" />
        </label>
      </div>
    </div>
  );
}

/** "5,0 MB" for a file over the limit, with one decimal; never below "2,1 MB", so it never reads as allowed. */
const megabytes = (bytes: number) => `${Math.max(2.1, Math.round((bytes / (1024 * 1024)) * 10) / 10).toLocaleString("es-AR", { minimumFractionDigits: 1, maximumFractionDigits: 1 })} MB`;

export default function ProfilePage() {
  const me = useMe();
  const update = useUpdateMe();
  const currentUrl = useAvatarUrl(me.data?.user.avatar_path);
  const input = useRef<HTMLInputElement>(null);

  const [name, setName] = useState<string | null>(null); // null = untouched, shows the saved name
  const [picked, setPicked] = useState<{ url: string; image: HTMLImageElement } | null>(null);
  const [crop, setCrop] = useState({ zoom: 1, x: 0, y: 0 });
  const [removing, setRemoving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const [busy, setBusy] = useState(false);

  // Free the preview's object URL when it is replaced or the screen closes.
  useEffect(() => () => void (picked && URL.revokeObjectURL(picked.url)), [picked]);

  if (!me.data) return me.error ? <ErrorBox>{errorText(me.error)}</ErrorBox> : <Spinner />;
  const { user, organization } = me.data;
  const hasPhoto = !!user.avatar_path && !removing;
  const shownName = name ?? user.name;
  const dirty = !!picked || removing || shownName.trim() !== user.name;

  const choose = (file: File | undefined) => {
    setError(null);
    setSaved(false);
    if (!file) return;
    // The chosen file must already meet the limits (JPG, PNG or WebP, up to 2 MB): checking only the
    // cropped WebP let any big photo through, because the crop always comes out small.
    const problem = avatarProblem(file);
    if (problem) return setError(AVATAR_TYPES.includes(file.type) ? `Esa foto pesa ${megabytes(file.size)} y el máximo es 2 MB. Elegí una más liviana.` : problem);
    const url = URL.createObjectURL(file);
    const image = new Image();
    image.onload = () => {
      setPicked({ url, image });
      setCrop({ zoom: 1, x: 0, y: 0 });
      setRemoving(false);
    };
    image.onerror = () => {
      URL.revokeObjectURL(url);
      setError("No pudimos abrir esa imagen. Probá con otra foto.");
    };
    image.src = url;
  };

  const save = async () => {
    setError(null);
    setSaved(false);
    if (!shownName.trim()) return setError("Completá el nombre.");
    setBusy(true);
    try {
      const body: { name?: string; avatar_path?: string | null } = {};
      if (shownName.trim() !== user.name) body.name = shownName.trim();
      if (picked) {
        const file = await cropToFile(picked.image, squareCrop(picked.image.naturalWidth, picked.image.naturalHeight, crop.zoom, crop.x, crop.y));
        const problem = avatarProblem(file);
        if (problem) throw new Error(problem);
        body.avatar_path = await uploadAvatar(organization.id, user.id, file);
      } else if (removing) {
        body.avatar_path = null;
      }
      await update.mutateAsync(body);
      // The file goes only after the API stopped pointing at it.
      if (removing && !picked) await removeAvatar(organization.id, user.id).catch(() => {});
      setPicked(null);
      setRemoving(false);
      setName(null);
      setSaved(true);
    } catch (e) {
      setError(e instanceof Error && !("problem" in e) ? e.message : errorText(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="grid max-w-[720px] gap-5">
      <PageHeader title="Mi perfil" subtitle="Tu nombre y tu foto se ven en el menú, en los leads que tenés asignados y en el historial." />
      <Card>
        <CardHeader title="Foto" subtitle="JPG, PNG o WebP, de hasta 2 MB." />
        <div className="grid gap-4 p-4">
          {picked ? (
            <Cropper src={picked.url} image={picked.image} zoom={crop.zoom} x={crop.x} y={crop.y} onZoom={(zoom) => setCrop((c) => ({ ...c, zoom }))} onX={(x) => setCrop((c) => ({ ...c, x }))} onY={(y) => setCrop((c) => ({ ...c, y }))} />
          ) : (
            <Avatar name={shownName || user.name} size={96} src={hasPhoto ? currentUrl : null} />
          )}
          <input ref={input} type="file" accept="image/jpeg,image/png,image/webp" hidden aria-label="Elegir foto" onChange={(e) => (choose(e.target.files?.[0]), (e.target.value = ""))} />
          <div className="flex flex-wrap gap-2">
            <Button onClick={() => input.current?.click()} disabled={busy}>
              {picked ? "Elegir otra foto" : hasPhoto ? "Cambiar foto" : "Subir foto"}
            </Button>
            {picked ? (
              <Button variant="ghost" onClick={() => setPicked(null)} disabled={busy}>
                Descartar
              </Button>
            ) : hasPhoto ? (
              <Button variant="ghost" onClick={() => (setRemoving(true), setSaved(false))} disabled={busy}>
                Quitar foto
              </Button>
            ) : null}
          </div>
          {removing && <p className="text-body text-muted">Al guardar, vuelven tus iniciales.</p>}
        </div>
      </Card>
      <Card>
        <CardHeader title="Datos" />
        <div className="grid gap-4 p-4">
          <Field label="Nombre" error={!shownName.trim() && "Completá el nombre."}>
            <Input value={shownName} maxLength={200} onChange={(e) => (setName(e.target.value), setSaved(false))} autoComplete="name" />
          </Field>
          <Field label="Email" hint="Con este correo ingresás; no se cambia desde acá.">
            <Input value={user.email} readOnly disabled />
          </Field>
          <Field label="Rol">
            <Input value={ROLE[user.role] ?? user.role} readOnly disabled />
          </Field>
        </div>
      </Card>
      {error && <ErrorBox>{error}</ErrorBox>}
      {saved && (
        <p role="status" className="text-body text-[var(--positive,inherit)]">
          Listo, guardamos tu perfil.
        </p>
      )}
      <div>
        <Button variant="primary" onClick={save} disabled={busy || !dirty}>
          {busy ? "Guardando…" : "Guardar cambios"}
        </Button>
      </div>
    </div>
  );
}
