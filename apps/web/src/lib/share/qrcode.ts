/**
 * QR helper backed by the `qrcode` package (MIT).
 * The encoder is imported lazily so the dependency stays out of the first-load
 * bundle; it is only fetched when someone opens the share card.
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
): Promise<void> {
  const { dark = "#000000", light = "#ffffff", quietZone = 1 } = options;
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
    ctx.drawImage(canvas, x, y);
  } catch {
    // A failed encode should not break the whole card.
    ctx.fillStyle = light;
    ctx.fillRect(x, y, size, size);
    ctx.fillStyle = dark;
    ctx.fillRect(x, y, size, size);
  }
}
