"use client";

import { useEffect, useState, type ReactNode } from "react";

import { Card } from "@/components/ui";
import { usePublicBranding } from "@/lib/api/queries";
import { resolveSlug } from "@/lib/tenant/slug";
import { DEFAULT_TITLE, applyBrand } from "@/lib/tenant/theme";

/** Centered card for the short screens around signing in, with the organization's name and colors (?org= / subdomain). */
export function AuthCard({ title, children }: { title: string; children: ReactNode }) {
  const [slug, setSlug] = useState<string | null>(null);
  useEffect(() => setSlug(resolveSlug(window.location.host, window.location.search)), []);
  const branding = usePublicBranding(slug);
  const brand = branding.data?.branding;
  useEffect(() => applyBrand(brand ?? null), [brand]);

  return (
    <main className="flex min-h-dvh items-center justify-center p-6">
      <div className="w-full max-w-[380px] space-y-4">
        <p className="text-center text-section font-semibold">{brand?.display_name ?? DEFAULT_TITLE}</p>
        <Card className="space-y-4 p-5">
          <h1 className="text-title font-semibold tracking-[-0.01em]">{title}</h1>
          {children}
        </Card>
      </div>
    </main>
  );
}
