import type { AguavistaLot } from "@/lib/api/types";

/**
 * Renders the plan with one lot highlighted and downloads it as a JPEG, cropped around the
 * lot so it reads well when sent by WhatsApp.
 */
export async function downloadLotImage(opts: { imageUrl: string; width: number; height: number; lot: AguavistaLot; title: string }) {
  const { imageUrl, width, height, lot, title } = opts;
  if (!lot.polygon) return;
  const img = await new Promise<HTMLImageElement>((resolve, reject) => {
    const i = new Image();
    // The plan lives in Supabase Storage (another origin, which answers with CORS): without this the
    // canvas is tainted and toBlob throws. Harmless for a same-origin image (the demo).
    i.crossOrigin = "anonymous";
    i.onload = () => resolve(i);
    i.onerror = reject;
    i.src = imageUrl;
  });
  const xs = lot.polygon.map((p) => p[0]! * width);
  const ys = lot.polygon.map((p) => p[1]! * height);
  const cx = (Math.min(...xs) + Math.max(...xs)) / 2;
  const cy = (Math.min(...ys) + Math.max(...ys)) / 2;
  const cropW = Math.min(width, 1400);
  const cropH = Math.min(height, 1000);
  const sx = Math.min(Math.max(cx - cropW / 2, 0), width - cropW);
  const sy = Math.min(Math.max(cy - cropH / 2, 0), height - cropH);

  const canvas = document.createElement("canvas");
  canvas.width = cropW;
  canvas.height = cropH + 70;
  const ctx = canvas.getContext("2d")!;
  ctx.fillStyle = "#ffffff";
  ctx.fillRect(0, 0, canvas.width, canvas.height);
  ctx.drawImage(img, sx, sy, cropW, cropH, 0, 0, cropW, cropH);

  ctx.beginPath();
  lot.polygon.forEach(([x, y], i) => (i ? ctx.lineTo(x! * width - sx, y! * height - sy) : ctx.moveTo(x! * width - sx, y! * height - sy)));
  ctx.closePath();
  ctx.fillStyle = "rgba(225, 29, 72, 0.35)";
  ctx.fill();
  ctx.lineWidth = 8;
  ctx.strokeStyle = "#e11d48";
  ctx.stroke();

  ctx.fillStyle = "#111111";
  ctx.font = "600 30px sans-serif";
  ctx.fillText(title, 24, cropH + 46);

  const blob = await new Promise<Blob | null>((r) => canvas.toBlob(r, "image/jpeg", 0.85));
  if (!blob) return;
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = `${title.toLowerCase().replace(/[^a-z0-9]+/g, "-")}.jpg`;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}
