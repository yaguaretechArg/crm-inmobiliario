import Link from "next/link";
import type { ComponentProps, ReactNode } from "react";

import { cn, initials } from "@/lib/format";

// ───────── Button ─────────
type ButtonVariant = "primary" | "secondary" | "ghost";
const buttonBase =
  "inline-flex h-[var(--control-height)] items-center justify-center gap-1.5 whitespace-nowrap rounded-control px-3 text-[13.5px] font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-50";
const buttonVariants: Record<ButtonVariant, string> = {
  primary: "bg-brand text-brand-ink hover:brightness-110",
  secondary: "border border-control bg-surface text-text hover:bg-raised",
  ghost: "text-muted hover:bg-active hover:text-text",
};

export function Button({ variant = "secondary", className, ...props }: ComponentProps<"button"> & { variant?: ButtonVariant }) {
  return <button type="button" className={cn(buttonBase, buttonVariants[variant], className)} {...props} />;
}

export function ButtonLink({ variant = "secondary", className, ...props }: ComponentProps<typeof Link> & { variant?: ButtonVariant }) {
  return <Link className={cn(buttonBase, buttonVariants[variant], className)} {...props} />;
}

// ───────── Form controls ─────────
const control =
  "h-[var(--control-height)] w-full rounded-control border border-control bg-surface px-2.5 text-[13.5px] text-text placeholder:text-faint focus:border-brand focus:outline-none";

export function Input({ className, ...props }: ComponentProps<"input">) {
  // Full width unless the caller sets a width.
  return <input className={cn(control.replace("w-full ", ""), /(^|\s)w-/.test(className ?? "") ? "" : "w-full", className)} {...props} />;
}

export function Textarea({ className, ...props }: ComponentProps<"textarea">) {
  return <textarea className={cn(control, "h-auto min-h-20 py-2", className)} {...props} />;
}

export function Select({ className, children, ...props }: ComponentProps<"select">) {
  return (
    // Full width unless the caller sets a width, so long options never push the layout wider.
    <select className={cn(control.replace("w-full ", ""), /(^|\s)w-/.test(className ?? "") ? "" : "w-full", "max-w-full pr-7", className)} {...props}>
      {children}
    </select>
  );
}

export function Field({ label, hint, error, children }: { label: string; hint?: ReactNode; error?: ReactNode; children: ReactNode }) {
  return (
    <label className="flex flex-col gap-1">
      <span className="text-small font-medium text-muted">{label}</span>
      {children}
      {error ? <span className="text-small text-negative">{error}</span> : hint ? <span className="text-small text-faint">{hint}</span> : null}
    </label>
  );
}

// ───────── Pill ─────────
export type Tone = "ok" | "bad" | "warn" | "info" | "neutral" | "brand";
const tones: Record<Tone, string> = {
  ok: "bg-[var(--pill-positive-bg)] text-[var(--pill-positive-ink)]",
  bad: "bg-[var(--pill-negative-bg)] text-[var(--pill-negative-ink)]",
  warn: "bg-[var(--pill-warning-bg)] text-[var(--pill-warning-ink)]",
  info: "bg-[var(--pill-info-bg)] text-[var(--pill-info-ink)]",
  neutral: "bg-[var(--pill-neutral-bg)] text-[var(--pill-neutral-ink)]",
  brand: "bg-brand-soft text-brand-text",
};

export function Pill({ tone = "neutral", children, className }: { tone?: Tone; children: ReactNode; className?: string }) {
  return (
    <span className={cn("inline-flex h-[22px] flex-none items-center gap-1 whitespace-nowrap rounded-full px-2 text-[12px] font-medium leading-none", tones[tone], className)}>
      {children}
    </span>
  );
}

// ───────── Card ─────────
export function Card({ className, ...props }: ComponentProps<"section">) {
  return <section className={cn("min-w-0 rounded-card border border-border bg-surface", className)} {...props} />;
}

export function CardHeader({ title, subtitle, action }: { title: ReactNode; subtitle?: ReactNode; action?: ReactNode }) {
  return (
    <div className="flex items-start justify-between gap-3 border-b border-rule px-4 py-3">
      <div className="min-w-0">
        <h2 className="text-section font-semibold">{title}</h2>
        {subtitle && <p className="mt-0.5 text-small text-muted">{subtitle}</p>}
      </div>
      {action}
    </div>
  );
}

// ───────── Page header ─────────
export function PageHeader({ crumbs, title, subtitle, actions }: { crumbs?: Array<{ label: string; href?: string }>; title: ReactNode; subtitle?: ReactNode; actions?: ReactNode }) {
  return (
    <div className="flex flex-wrap items-end justify-between gap-4">
      <div className="min-w-0">
        {crumbs && (
          <nav aria-label="Ubicación" className="mb-1 flex flex-wrap gap-1 text-small text-muted">
            {crumbs.map((c, i) => (
              <span key={i} className="flex gap-1">
                {i > 0 && <span aria-hidden>/</span>}
                {c.href ? (
                  <Link href={c.href} className="hover:text-text hover:underline">
                    {c.label}
                  </Link>
                ) : (
                  c.label
                )}
              </span>
            ))}
          </nav>
        )}
        <h1 className="text-title font-semibold leading-7">{title}</h1>
        {subtitle && <p className="mt-1 text-muted">{subtitle}</p>}
      </div>
      {actions && <div className="flex flex-wrap gap-2">{actions}</div>}
    </div>
  );
}

// ───────── States ─────────
export function Spinner({ label = "Cargando…" }: { label?: string }) {
  return (
    <div role="status" className="flex items-center gap-2 py-10 text-muted">
      <span className="size-4 animate-spin rounded-full border-2 border-control border-t-brand" aria-hidden />
      {label}
    </div>
  );
}

export function EmptyState({ title, children, action }: { title: string; children?: ReactNode; action?: ReactNode }) {
  return (
    <div className="flex flex-col items-center gap-2 px-6 py-12 text-center">
      <p className="text-section font-semibold">{title}</p>
      {children && <p className="max-w-sm text-muted">{children}</p>}
      {action}
    </div>
  );
}

export function ErrorBox({ children }: { children: ReactNode }) {
  return (
    <div role="alert" className="rounded-control border border-[var(--pill-negative-bg)] bg-[var(--pill-negative-bg)] px-3 py-2 text-[13px] text-[var(--pill-negative-ink)]">
      {children}
    </div>
  );
}

// ───────── Avatar ─────────
export function Avatar({ name, size = 28, src }: { name: string; size?: number; src?: string | null }) {
  return (
    <span
      aria-hidden
      className="relative inline-flex flex-none items-center justify-center overflow-hidden rounded-full bg-brand-soft font-semibold text-brand-text"
      style={{ width: size, height: size, fontSize: Math.round(size * 0.4) }}
    >
      {initials(name)}
      {src && (
        // eslint-disable-next-line @next/next/no-img-element
        <img src={src} alt="" className="absolute inset-0 size-full object-cover" onError={(e) => (e.currentTarget.hidden = true)} />
      )}
    </span>
  );
}

// ───────── Definition list ─────────
export function Facts({ items }: { items: Array<[string, ReactNode]> }) {
  return (
    <dl className="grid grid-cols-[minmax(110px,auto)_1fr] gap-x-4 gap-y-2.5 text-[13.5px]">
      {items.map(([k, v]) => (
        <div key={k} className="contents">
          <dt className="text-muted">{k}</dt>
          <dd className="min-w-0">{v}</dd>
        </div>
      ))}
    </dl>
  );
}

// ───────── Choice chips ─────────
/** A short single choice shown all at once (channel, operation, interaction type). */
export function Chips<T extends string>({ label, value, options, onChange, disabled }: { label: string; value: T; options: Array<[T, ReactNode]>; onChange: (v: T) => void; disabled?: boolean }) {
  return (
    <div role="radiogroup" aria-label={label} className="flex flex-wrap gap-1.5">
      {options.map(([v, text]) => (
        <button
          key={v}
          type="button"
          role="radio"
          aria-checked={value === v}
          disabled={disabled}
          onClick={() => onChange(v)}
          className={cn(
            "press h-8 rounded-full border px-3 text-[13px] transition-colors duration-200 disabled:cursor-not-allowed disabled:opacity-50",
            value === v ? "border-brand bg-brand text-brand-ink font-medium" : "border-border bg-surface text-muted hover:border-control hover:text-text",
          )}
        >
          {text}
        </button>
      ))}
    </div>
  );
}
