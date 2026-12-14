/**
 * Square crop of a profile photo. `zoom` ≥ 1 enlarges the part shown; `x` and `y` (−1…1) move
 * the window across the image (0 = centered). Pure geometry apart from `cropToFile`.
 */
export type SquareCrop = { sx: number; sy: number; side: number };

export function squareCrop(width: number, height: number, zoom: number, x: number, y: number): SquareCrop {
  const side = Math.min(width, height) / Math.max(1, zoom);
  const clamp = (v: number) => Math.max(-1, Math.min(1, v));
  return { side, sx: ((width - side) / 2) * (1 + clamp(x)), sy: ((height - side) / 2) * (1 + clamp(y)) };
}

export const AVATAR_PIXELS = 512;

/** Draws the crop at 512×512 and returns it as a WebP (small, so it stays under the 2 MB limit). */
export async function cropToFile(image: CanvasImageSource & { width: number; height: number }, crop: SquareCrop): Promise<File> {
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = AVATAR_PIXELS;
  canvas.getContext("2d")!.drawImage(image, crop.sx, crop.sy, crop.side, crop.side, 0, 0, AVATAR_PIXELS, AVATAR_PIXELS);
  const blob = await new Promise<Blob | null>((ok) => canvas.toBlob(ok, "image/webp", 0.9));
  if (!blob) throw new Error("No pudimos recortar la foto.");
  return new File([blob], "avatar.webp", { type: blob.type || "image/webp" });
}
