/**
 * QR helper backed by the `qrcode` package (MIT).
 * The encoder is imported lazily so the dependency stays out of the first-load
 * bundle; it is only fetched when someone opens the share card.
 *
 * The drawing helper scales the offscreen canvas to the requested box instead
 * of trusting the encoder's internal scale, and reports failure to the caller
 * so the footer can hide the "scan me" hint instead of drawing a dead block.
 */

export type QrDrawOptions = {
  dark?: string;
  light?: string;
  quietZone?: number;
};

export async function drawQrOnCanvas(
  ctx: CanvasRenderingContext2D,
  text: string,
  x: number,
  y: number,
  size: number,
  options: QrDrawOptions = {}
): Promise<boolean> {
  const { dark = "#000000", light = "#ffffff", quietZone = 1 } = options;
  if (!text) {
    return false;
  }
  const canvas = document.createElement("canvas");
  canvas.width = size;
  canvas.height = size;
  try {
    const { default: QRCode } = await import("qrcode");
    await QRCode.toCanvas(canvas, text, {
      errorCorrectionLevel: "M",
      margin: quietZone,
      width: size,
      color: { dark, light }
    });
    ctx.save();
    ctx.imageSmoothingEnabled = false;
    ctx.drawImage(canvas, x, y, size, size);
    ctx.restore();
    return true;
  } catch {
    return false;
  }
}
