// Renders the shareable arcade card (1080x1080 PNG) with the Canvas 2D API.
// The visual language follows the Arcadegent pixel logo: cream paper inside a
// sage pixel frame, the rainbow lanes as a faint watermark, and dot-matrix
// statistics. Everything is drawn locally; the QR encoder is lazy-loaded.

import { resolveTitleIconUrl } from "@/lib/arcade/titleIcons";
import type { ArcadeTitleSummary } from "@/types";
import { drawQrOnCanvas } from "./qrcode";

export const SHARE_CARD_WIDTH = 1080;
export const SHARE_CARD_HEIGHT = 1080;

const W = SHARE_CARD_WIDTH;
const H = SHARE_CARD_HEIGHT;
const MARGIN = 84;
const CONTENT_WIDTH = W - MARGIN * 2;
const FOOTER_TOP = 900;
const MAX_TITLES = 6;
const BRAND_ICON_URL = "/icons/icon-192.png";

const SANS_STACK =
  '"PingFang SC", "Hiragino Sans GB", "Noto Sans SC", "Microsoft YaHei", system-ui, -apple-system, sans-serif';

const COLORS = {
  paper: "#F6F3DE",
  paperLight: "#FCFAF0",
  ink: "#121A18",
  muted: "#5B6F68",
  sage: "#A9C68C",
  sageDeep: "#628B4C",
  sageSoft: "#DCE8CA",
  sageGhost: "#EAF1DD",
  titleShadow: "#D2E2BC"
} as const;

// Lane colours mirror the logo rainbow, used for notes and machine list accents.
const LANE_COLORS = ["#E4564E", "#EF9638", "#E9C141", "#66B657", "#4B8ED5", "#9A60CE"] as const;

// ---------------------------------------------------------------------------
// 5×7 dot-matrix glyph table
// ---------------------------------------------------------------------------

const PIXEL_GLYPHS: Record<string, string> = {
  "0": "01110 10001 10011 10101 11001 10001 01110",
  "1": "00100 01100 00100 00100 00100 00100 01110",
  "2": "01110 10001 00001 00010 00100 01000 11111",
  "3": "11110 00001 00001 01110 00001 00001 11110",
  "4": "00010 00110 01010 10010 11111 00010 00010",
  "5": "11111 10000 11110 00001 00001 10001 01110",
  "6": "00110 01000 10000 11110 10001 10001 01110",
  "7": "11111 00001 00010 00100 01000 01000 01000",
  "8": "01110 10001 10001 01110 10001 10001 01110",
  "9": "01110 10001 10001 01111 00001 00010 01100",
  A: "01110 10001 10001 11111 10001 10001 10001",
  B: "11110 10001 10001 11110 10001 10001 11110",
  C: "01110 10001 10000 10000 10000 10001 01110",
  D: "11110 10001 10001 10001 10001 10001 11110",
  E: "11111 10000 10000 11110 10000 10000 11111",
  F: "11111 10000 10000 11110 10000 10000 10000",
  G: "01110 10001 10000 10111 10001 10001 01111",
  H: "10001 10001 10001 11111 10001 10001 10001",
  I: "01110 00100 00100 00100 00100 00100 01110",
  J: "00111 00010 00010 00010 00010 10010 01100",
  K: "10001 10010 10100 11000 10100 10010 10001",
  L: "10000 10000 10000 10000 10000 10000 11111",
  M: "10001 11011 10101 10101 10001 10001 10001",
  N: "10001 10001 11001 10101 10011 10001 10001",
  O: "01110 10001 10001 10001 10001 10001 01110",
  P: "11110 10001 10001 11110 10000 10000 10000",
  Q: "01110 10001 10001 10001 10101 10010 01101",
  R: "11110 10001 10001 11110 10100 10010 10001",
  S: "01111 10000 10000 01110 00001 00001 11110",
  T: "11111 00100 00100 00100 00100 00100 00100",
  U: "10001 10001 10001 10001 10001 10001 01110",
  V: "10001 10001 10001 10001 10001 01010 00100",
  W: "10001 10001 10001 10101 10101 10101 01010",
  X: "10001 10001 01010 00100 01010 10001 10001",
  Y: "10001 10001 01010 00100 00100 00100 00100",
  Z: "11111 00001 00010 00100 01000 10000 11111",
  ".": "00000 00000 00000 00000 00000 01100 01100",
  "-": "00000 00000 00000 11111 00000 00000 00000",
  ":": "00000 01100 01100 00000 01100 01100 00000",
  "/": "00001 00010 00010 00100 01000 01000 10000",
  "+": "00000 00100 00100 11111 00100 00100 00000",
  "×": "00000 10001 01010 00100 01010 10001 00000",
  "!": "00100 00100 00100 00100 00100 00000 00100",
  "%": "11000 11001 00010 00100 01000 10011 00011",
};

// Small pixel-art icons for HUD and chips
const SPARKLE: readonly string[] = ["00100", "00100", "11011", "00100", "00100"];
const PIN: readonly string[] = ["0111110","1111111","1100011","1100011","1111111","0111110","0011100","0001000"];
const CLOCK: readonly string[] = ["0111110","1100011","1001001","1001111","1000001","1100011","0111110"];
const NOTE: readonly string[] = ["001100","001010","001001","001000","001000","111000","111000","011000"];

export type ArcadeShareCardData = {
  shopId: number | null;
  name: string;
  regionLabel: string;
  address: string | null;
  kindCount: number;
  totalMachines: number | null;
  priceText: string | null;
  openingHours: string[];
  titles: ArcadeTitleSummary[];
  mapped: boolean;
  updatedDate: string | null;
  /** Source URL for QR code */
  sourceUrl?: string | null;
};

type Ctx = CanvasRenderingContext2D;
type Align = "left" | "center" | "right";

// ---------------------------------------------------------------------------
// Primitive helpers
// ---------------------------------------------------------------------------

function font(size: number, weight = 400): string {
  return `${weight} ${size}px ${SANS_STACK}`;
}

function snap(value: number, grid: number): number {
  return Math.round(value / grid) * grid;
}

function tracePixelRect(ctx: Ctx, x: number, y: number, w: number, h: number, s: number) {
  ctx.moveTo(x + 2 * s, y);
  ctx.lineTo(x + w - 2 * s, y); ctx.lineTo(x + w - 2 * s, y + s);
  ctx.lineTo(x + w - s, y + s); ctx.lineTo(x + w - s, y + 2 * s);
  ctx.lineTo(x + w, y + 2 * s); ctx.lineTo(x + w, y + h - 2 * s);
  ctx.lineTo(x + w - s, y + h - 2 * s); ctx.lineTo(x + w - s, y + h - s);
  ctx.lineTo(x + w - 2 * s, y + h - s); ctx.lineTo(x + w - 2 * s, y + h);
  ctx.lineTo(x + 2 * s, y + h); ctx.lineTo(x + 2 * s, y + h - s);
  ctx.lineTo(x + s, y + h - s); ctx.lineTo(x + s, y + h - 2 * s);
  ctx.lineTo(x, y + h - 2 * s); ctx.lineTo(x, y + 2 * s);
  ctx.lineTo(x + s, y + 2 * s); ctx.lineTo(x + s, y + s);
  ctx.lineTo(x + 2 * s, y + s); ctx.closePath();
}

function fillPixelRect(ctx: Ctx, x: number, y: number, w: number, h: number, s: number, color: string) {
  ctx.beginPath();
  tracePixelRect(ctx, x, y, w, h, s);
  ctx.fillStyle = color;
  ctx.fill();
}

type PixelPanelStyle = { step: number; border: number; borderColor: string; fill: string; shadow?: string; shadowOffset?: number };

function drawPixelPanel(ctx: Ctx, x: number, y: number, w: number, h: number, style: PixelPanelStyle) {
  if (style.shadow) {
    const off = style.shadowOffset ?? 8;
    fillPixelRect(ctx, x + off, y + off, w, h, style.step, style.shadow);
  }
  fillPixelRect(ctx, x, y, w, h, style.step, style.borderColor);
  fillPixelRect(ctx, x + style.border, y + style.border, w - style.border * 2, h - style.border * 2, style.step, style.fill);
}

function drawBitmap(ctx: Ctx, rows: readonly string[], x: number, y: number, px: number, color: string) {
  ctx.fillStyle = color;
  rows.forEach((row, ri) => {
    for (let ci = 0; ci < row.length; ci += 1) {
      if (row[ci] === "1") ctx.fillRect(x + ci * px, y + ri * px, px, px);
    }
  });
}

function pixelTextWidth(text: string, px: number): number {
  const count = Array.from(text).length;
  return count === 0 ? 0 : px * (count * 6 - 1);
}

function canDrawPixelText(text: string): boolean {
  return text.length > 0 && Array.from(text.toUpperCase()).every((c) => c === " " || c in PIXEL_GLYPHS);
}

function drawPixelText(ctx: Ctx, text: string, x: number, y: number, px: number, color: string, align: Align = "left"): number {
  const width = pixelTextWidth(text, px);
  let cursor = Math.round(align === "center" ? x - width / 2 : align === "right" ? x - width : x);
  for (const char of Array.from(text.toUpperCase())) {
    const glyph = PIXEL_GLYPHS[char];
    if (glyph) drawBitmap(ctx, glyph.split(" "), cursor, y, px, color);
    cursor += px * 6;
  }
  return width;
}

function pixelDotsH(ctx: Ctx, x1: number, x2: number, y: number, px: number, gap: number, color: string) {
  ctx.fillStyle = color;
  for (let x = x1; x + px <= x2; x += px + gap) ctx.fillRect(Math.round(x), Math.round(y), px, px);
}

function pixelDotsV(ctx: Ctx, x: number, y1: number, y2: number, px: number, gap: number, color: string) {
  ctx.fillStyle = color;
  for (let y = y1; y + px <= y2; y += px + gap) ctx.fillRect(Math.round(x - px / 2), Math.round(y), px, px);
}

function pixelLine(ctx: Ctx, x0: number, y0: number, x1: number, y1: number, px: number, color: string) {
  const steps = Math.max(1, Math.ceil(Math.max(Math.abs(x1 - x0), Math.abs(y1 - y0)) / px));
  ctx.fillStyle = color;
  for (let i = 0; i <= steps; i += 1) {
    const t = i / steps;
    ctx.fillRect(snap(x0 + (x1 - x0) * t, px) - px / 2, snap(y0 + (y1 - y0) * t, px) - px / 2, px, px);
  }
}

function tokenizeText(text: string): string[] {
  const tokens: string[] = [];
  for (const part of text.split(/(\s+)/)) {
    if (!part) continue;
    if (/^\s+$/.test(part)) { tokens.push(" "); continue; }
    if (/[\u3040-\u30ff\u3400-\u9fff]/.test(part)) tokens.push(...Array.from(part));
    else tokens.push(part);
  }
  return tokens;
}

function wrapText(ctx: Ctx, text: string, maxWidth: number): string[] {
  const lines: string[] = [];
  let line = "";
  for (const token of tokenizeText(text.trim())) {
    // A single unbroken token wider than the line (long English names with
    // underscores/hyphens, URLs) must be split at character level.
    if (!line && ctx.measureText(token).width > maxWidth) {
      let chunk = "";
      for (const char of Array.from(token)) {
        if (chunk && ctx.measureText(chunk + char).width > maxWidth) {
          lines.push(chunk);
          chunk = char;
        } else {
          chunk += char;
        }
      }
      line = chunk;
      continue;
    }
    const candidate = line + token;
    if (line && ctx.measureText(candidate).width > maxWidth) {
      lines.push(line.trimEnd());
      line = token === " " ? "" : token;
    } else {
      line = candidate;
    }
  }
  if (line.trim()) lines.push(line.trimEnd());
  return lines;
}

function ellipsize(ctx: Ctx, text: string, maxWidth: number): string {
  if (ctx.measureText(text).width <= maxWidth) return text;
  // Code-point safe truncation keeps surrogate pairs (emoji, rare CJK) intact.
  const chars = Array.from(text);
  let end = chars.length;
  while (end > 0 && ctx.measureText(`${chars.slice(0, end).join("")}…`).width > maxWidth) {
    end -= 1;
  }
  return `${chars.slice(0, end).join("")}…`;
}

function fitTitle(ctx: Ctx, text: string, maxWidth: number): { size: number; lines: string[] } {
  const source = text.trim() || "未命名机厅";
  for (let size = 92; size >= 56; size -= 2) {
    ctx.font = font(size, 700);
    const lines = wrapText(ctx, source, maxWidth);
    if (lines.length <= 2 && lines.every((line) => ctx.measureText(line).width <= maxWidth)) {
      return { size, lines };
    }
  }
  ctx.font = font(56, 700);
  const wrapped = wrapText(ctx, source, maxWidth);
  if (wrapped.length > 2) {
    // Keep the cut visible: the last line always ends with an ellipsis.
    const lines = wrapped.slice(0, 2);
    lines[1] = ellipsize(ctx, `${lines[1]}…`, maxWidth);
    return { size: 56, lines };
  }
  return {
    size: 56,
    lines: wrapped.map((line) => ellipsize(ctx, line, maxWidth))
  };
}

function hashString(text: string): number {
  let hash = 2166136261;
  for (const char of text) { hash ^= char.codePointAt(0) ?? 0; hash = Math.imul(hash, 16777619); }
  return hash >>> 0;
}

function seededRandom(seed: number): () => number {
  let state = seed >>> 0 || 0x9e3779b9;
  return () => {
    state = (state + 0x6d2b79f5) >>> 0;
    let t = state;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function loadImage(url: string | null): Promise<HTMLImageElement | null> {
  if (!url) return Promise.resolve(null);
  return new Promise((resolve) => {
    const img = new Image();
    img.onload = () => resolve(img);
    img.onerror = () => resolve(null);
    img.src = url;
  });
}

// ---------------------------------------------------------------------------
// Background & frame
// ---------------------------------------------------------------------------

function drawBackground(ctx: Ctx) {
  ctx.fillStyle = COLORS.paper;
  ctx.fillRect(0, 0, W, H);
  ctx.fillStyle = "rgba(98, 139, 76, 0.09)";
  for (let x = 52; x < W - 40; x += 32)
    for (let y = 52; y < H - 40; y += 32)
      ctx.fillRect(x, y, 3, 3);
  ctx.beginPath();
  tracePixelRect(ctx, 22, 22, W - 44, H - 44, 8);
  tracePixelRect(ctx, 32, 32, W - 64, H - 64, 8);
  ctx.fillStyle = COLORS.sage;
  ctx.fill("evenodd");
}

// ---------------------------------------------------------------------------
// Header: logo + wordmark + card ID
// ---------------------------------------------------------------------------

function drawHeader(ctx: Ctx, data: ArcadeShareCardData, logo: HTMLImageElement | null) {
  const top = 46, size = 58;
  if (logo) {
    ctx.save();
    ctx.imageSmoothingEnabled = false;
    ctx.drawImage(logo, MARGIN, top, size, size);
    ctx.restore();
  } else {
    drawPixelPanel(ctx, MARGIN, top, size, size, { step: 8, border: 6, borderColor: COLORS.sage, fill: COLORS.paperLight });
  }
  ctx.textAlign = "left"; ctx.textBaseline = "alphabetic";
  ctx.fillStyle = COLORS.ink; ctx.font = font(29, 700);
  ctx.fillText("Arcadegent", MARGIN + size + 16, top + 28);
  ctx.fillStyle = COLORS.muted; ctx.font = font(16, 500);
  ctx.fillText("音游机厅指南", MARGIN + size + 16, top + 53);
  drawPixelText(ctx, "ARCADE CARD", W - MARGIN, top + 6, 3, COLORS.sageDeep, "right");
  if (data.shopId !== null)
    drawPixelText(ctx, `NO.${String(data.shopId).padStart(4, "0")}`, W - MARGIN, top + 34, 3, COLORS.ink, "right");
}

// ---------------------------------------------------------------------------
// Watermark helpers
// ---------------------------------------------------------------------------

function mixHex(color: string, target: string, amount: number): string {
  const from = Number.parseInt(color.slice(1), 16);
  const to = Number.parseInt(target.slice(1), 16);
  const channel = (shift: number) =>
    Math.round(((from >> shift) & 255) * (1 - amount) + ((to >> shift) & 255) * amount);
  return `rgb(${channel(16)}, ${channel(8)}, ${channel(0)})`;
}

// Watermark: the logo's rainbow lanes shrunk to a quiet background print.
function drawWatermark(ctx: Ctx, data: ArcadeShareCardData) {
  const vpX = 540;
  const vpY = 170;
  const judgeY = 566;
  const spread = 340;
  const laneGap = (spread * 2) / (LANE_COLORS.length - 1);
  const laneXs = LANE_COLORS.map((_, index) => vpX - spread + laneGap * index);
  const random = seededRandom(data.shopId ?? hashString(data.name));

  ctx.save();
  ctx.globalAlpha = 0.14;

  LANE_COLORS.forEach((color, index) => {
    pixelLine(
      ctx,
      vpX + (laneXs[index] - vpX) * 0.12,
      vpY + (judgeY - vpY) * 0.12,
      laneXs[index],
      judgeY,
      6,
      mixHex(color, COLORS.paper, 0.35)
    );
  });

  LANE_COLORS.forEach((color, index) => {
    const laneX = laneXs[index];
    const noteCount = 1 + Math.floor(random() * 2);
    const segment = 0.6 / noteCount;
    for (let note = 0; note < noteCount; note += 1) {
      const t = 0.22 + segment * note + random() * segment * 0.6;
      const cx = vpX + (laneX - vpX) * t;
      const cy = vpY + (judgeY - vpY) * t;
      const nw = Math.max(16, snap(16 + 26 * t, 6));
      const nh = t > 0.5 ? 10 : 6;
      ctx.fillStyle = color;
      ctx.fillRect(snap(cx - nw / 2, 3), snap(cy - nh / 2, 3), nw, nh);
    }
  });

  pixelDotsH(ctx, vpX - spread, vpX + spread, judgeY, 5, 7, COLORS.ink);

  ctx.restore();
}

// ---------------------------------------------------------------------------
// Chips (category + region tags)
// ---------------------------------------------------------------------------

function drawChip(ctx: Ctx, x: number, y: number, text: string, variant: "solid" | "outline", icon: readonly string[], maxWidth: number): number {
  const ch = 42, iconW = icon[0].length * 3 + 10;
  ctx.font = font(19, 600);
  const label = ellipsize(ctx, text, Math.max(40, maxWidth - 36 - iconW));
  const cw = Math.ceil(ctx.measureText(label).width) + 36 + iconW;
  if (variant === "solid") fillPixelRect(ctx, x, y, cw, ch, 4, COLORS.sageDeep);
  else { fillPixelRect(ctx, x, y, cw, ch, 4, COLORS.sage); fillPixelRect(ctx, x + 3, y + 3, cw - 6, ch - 6, 4, COLORS.paperLight); }
  const color = variant === "solid" ? COLORS.paperLight : COLORS.ink;
  drawBitmap(ctx, icon, x + 18, Math.round(y + (ch - icon.length * 3) / 2), 3, variant === "solid" ? color : COLORS.sageDeep);
  ctx.textAlign = "left"; ctx.textBaseline = "middle"; ctx.fillStyle = color;
  ctx.fillText(label, x + 18 + iconW, y + ch / 2 + 1);
  ctx.textBaseline = "alphabetic";
  return cw;
}

function drawChips(ctx: Ctx, data: ArcadeShareCardData, top: number): number {
  const w1 = drawChip(ctx, MARGIN, top, "音游机厅", "solid", NOTE, CONTENT_WIDTH);
  if (data.regionLabel) {
    const rx = MARGIN + w1 + 12;
    drawChip(ctx, rx, top, data.regionLabel.split(" / ").join(" · "), "outline", PIN, W - MARGIN - rx);
  }
  return top + 42;
}

// ---------------------------------------------------------------------------
// Title + meta
// ---------------------------------------------------------------------------

type FittedTitle = { size: number; lines: string[] };
type MetaRow = { icon: readonly string[]; iconColor: string; text: string; color: string; size: number };

type CardLayout = {
  title: FittedTitle;
  chipsTop: number;
  titleTop: number;
  metaTop: number;
  metaRows: MetaRow[];
  statsTop: number;
  machinesTop: number;
  rowsTop: number;
  rowHeight: number;
  visibleTitles: ArcadeTitleSummary[];
  overflowCount: number;
};

function buildMetaRows(data: ArcadeShareCardData): MetaRow[] {
  const rows: MetaRow[] = [];
  if (data.address?.trim()) {
    rows.push({
      icon: PIN,
      iconColor: data.mapped ? COLORS.sageDeep : COLORS.muted,
      text: data.address.trim(),
      color: COLORS.ink,
      size: 22
    });
  }
  if (data.openingHours.length > 0) {
    rows.push({
      icon: CLOCK,
      iconColor: COLORS.sageDeep,
      text: data.openingHours.slice(0, 2).join("  ·  "),
      color: COLORS.muted,
      size: 20
    });
  }
  return rows;
}

function computeCardLayout(ctx: Ctx, data: ArcadeShareCardData): CardLayout {
  const chipsTop = 124;
  const chipsBottom = chipsTop + 42;
  const titleTop = chipsBottom + 22;
  const title = fitTitle(ctx, data.name, CONTENT_WIDTH - 8);
  const titleBottom = titleTop + Math.round(title.size * 1.12) * title.lines.length;
  const metaTop = titleBottom + 10;
  const metaRows = buildMetaRows(data);
  const metaBottom = metaTop + metaRows.length * 36;
  const statsTop = Math.max(492, metaBottom + 16);
  const statsBottom = statsTop + 156;
  const machinesTop = statsBottom + 22;
  const rowsTop = machinesTop + 46;
  const visibleTitles = data.titles.slice(0, MAX_TITLES);
  const overflowCount = Math.max(0, data.titles.length - visibleTitles.length);
  const rowHeight = overflowCount > 0 ? 49 : 52;

  return {
    title,
    chipsTop,
    titleTop,
    metaTop,
    metaRows,
    statsTop,
    machinesTop,
    rowsTop,
    rowHeight,
    visibleTitles,
    overflowCount
  };
}

function drawTitle(ctx: Ctx, fitted: FittedTitle, top: number): number {
  const { size, lines } = fitted;
  const lh = Math.round(size * 1.12);
  ctx.textAlign = "left"; ctx.textBaseline = "alphabetic";
  let baseline = top + Math.round(size * 0.92);
  for (const line of lines) {
    ctx.fillStyle = COLORS.titleShadow; ctx.font = font(size, 700); ctx.fillText(line, MARGIN + 5, baseline + 5);
    ctx.fillStyle = COLORS.ink; ctx.fillText(line, MARGIN, baseline);
    baseline += lh;
  }
  return top + lh * lines.length;
}

function drawMeta(ctx: Ctx, rows: MetaRow[], top: number): number {
  let y = top;
  for (const row of rows) {
    drawBitmap(ctx, row.icon, MARGIN + 2, y + 6, 3, row.iconColor);
    ctx.textAlign = "left"; ctx.textBaseline = "alphabetic"; ctx.font = font(row.size, 500); ctx.fillStyle = row.color;
    ctx.fillText(ellipsize(ctx, row.text, CONTENT_WIDTH - 40), MARGIN + 36, y + 26);
    y += 36;
  }
  return y;
}

// ---------------------------------------------------------------------------
// Stats panel: TITLES | MACHINES | CREDIT
// ---------------------------------------------------------------------------

function drawStats(ctx: Ctx, data: ArcadeShareCardData, top: number): number {
  const h = 156;
  drawPixelPanel(ctx, MARGIN, top, CONTENT_WIDTH, h, {
    step: 8, border: 4, borderColor: COLORS.sage, fill: COLORS.sageGhost,
    shadow: COLORS.sageSoft, shadowOffset: 8,
  });

  const colW = CONTENT_WIDTH / 3;

  // --- Col 0: TITLES ---
  const c0x = Math.round(MARGIN + 34);
  drawPixelText(ctx, "TITLES", c0x, top + 22, 3, COLORS.sageDeep);
  const v0 = String(data.kindCount).padStart(2, "0");
  if (canDrawPixelText(v0)) {
    const count = Array.from(v0).length;
    const px = Math.max(4, Math.min(8, Math.floor((colW - 68) / (count * 6 - 1))));
    const so = Math.max(2, Math.round(px / 2));
    drawPixelText(ctx, v0, c0x + so, top + 50 + so, px, COLORS.sage);
    const vw = drawPixelText(ctx, v0, c0x, top + 50, px, COLORS.ink);
    ctx.textAlign = "left"; ctx.textBaseline = "alphabetic"; ctx.font = font(20, 600); ctx.fillStyle = COLORS.muted;
    ctx.fillText("种", c0x + vw + 8, top + 50 + px * 7);
  }
  ctx.font = font(17, 500); ctx.fillStyle = COLORS.muted;
  ctx.fillText("游戏种类", c0x, top + h - 18);
  pixelDotsV(ctx, MARGIN + colW, top + 24, top + h - 24, 4, 6, COLORS.sage);

  // --- Col 1: MACHINES ---
  const c1x = Math.round(MARGIN + colW + 34);
  drawPixelText(ctx, "MACHINES", c1x, top + 22, 3, COLORS.sageDeep);
  const v1 = data.totalMachines ? String(data.totalMachines).padStart(2, "0") : "--";
  if (canDrawPixelText(v1)) {
    const count = Array.from(v1).length;
    const px = Math.max(4, Math.min(8, Math.floor((colW - 68) / (count * 6 - 1))));
    const so = Math.max(2, Math.round(px / 2));
    drawPixelText(ctx, v1, c1x + so, top + 50 + so, px, COLORS.sage);
    const vw = drawPixelText(ctx, v1, c1x, top + 50, px, COLORS.ink);
    if (data.totalMachines) { ctx.font = font(20, 600); ctx.fillStyle = COLORS.muted; ctx.fillText("台", c1x + vw + 8, top + 50 + px * 7); }
  }
  ctx.font = font(17, 500); ctx.fillStyle = COLORS.muted;
  ctx.fillText("机台总数", c1x, top + h - 18);
  pixelDotsV(ctx, MARGIN + colW * 2, top + 24, top + h - 24, 4, 6, COLORS.sage);

  // --- Col 2: CREDIT ---
  const c2x = Math.round(MARGIN + colW * 2 + 34);
  drawPixelText(ctx, "CREDIT", c2x, top + 22, 3, COLORS.sageDeep);
  const v2 = data.priceText?.trim() || "--";
  const c2Max = colW - 68;
  const fitsPixel = canDrawPixelText(v2) && pixelTextWidth(v2, 4) <= c2Max;
  if (fitsPixel) {
    const count = Array.from(v2).length;
    const px = Math.max(4, Math.min(8, Math.floor(c2Max / (count * 6 - 1))));
    const so = Math.max(2, Math.round(px / 2));
    drawPixelText(ctx, v2, c2x + so, top + 50 + so, px, COLORS.sage);
    drawPixelText(ctx, v2, c2x, top + 50, px, COLORS.ink);
  } else {
    ctx.textAlign = "left"; ctx.textBaseline = "alphabetic";
    ctx.font = font(42, 700); ctx.fillStyle = COLORS.ink;
    ctx.fillText(ellipsize(ctx, v2, c2Max), c2x, top + 96);
  }
  ctx.textAlign = "left";
  ctx.font = font(17, 500); ctx.fillStyle = COLORS.muted;
  ctx.fillText("参考币价", c2x, top + h - 18);

  return top + h;
}

// ---------------------------------------------------------------------------
// Machine list
// ---------------------------------------------------------------------------

function drawMachines(ctx: Ctx, data: ArcadeShareCardData, icons: Array<HTMLImageElement | null>, layout: CardLayout) {
  const top = layout.machinesTop;
  ctx.textAlign = "left"; ctx.textBaseline = "alphabetic"; ctx.font = font(22, 700); ctx.fillStyle = COLORS.ink;
  ctx.fillText("主打机台", MARGIN, top + 22);
  const hw = ctx.measureText("主打机台").width;
  drawPixelText(ctx, "LINE-UP", Math.round(MARGIN + hw + 14), top + 6, 3, COLORS.sageDeep);
  if (data.titles.length > 0) {
    ctx.textAlign = "right"; ctx.font = font(17, 500); ctx.fillStyle = COLORS.muted;
    ctx.fillText(`共 ${data.kindCount} 种`, W - MARGIN, top + 22); ctx.textAlign = "left";
  }
  pixelDotsH(ctx, MARGIN, W - MARGIN, top + 36, 4, 6, COLORS.sage);

  const rowsTop = layout.rowsTop;
  const rowH = layout.rowHeight;
  const items = layout.visibleTitles;
  if (items.length === 0) {
    ctx.font = font(19, 500); ctx.fillStyle = COLORS.muted; ctx.fillText("机台信息待补充", MARGIN, rowsTop + 26); return;
  }
  const colGap = 24;
  const colW = (CONTENT_WIDTH - colGap) / 2;
  const iconSize = 40;
  items.forEach((item, index) => {
    const col = index % 2, row = Math.floor(index / 2);
    const ix = Math.round(MARGIN + col * (colW + colGap));
    const iy = rowsTop + row * rowH;
    const color = LANE_COLORS[index % LANE_COLORS.length];
    const name = item.title_name?.trim() || "未知机台";
    ctx.fillStyle = color; ctx.fillRect(ix, iy + 6, 6, 30);
    const iconX = ix + 18, iconY = iy + 1;
    fillPixelRect(ctx, iconX, iconY, iconSize, iconSize, 4, COLORS.sage);
    ctx.save();
    ctx.beginPath(); tracePixelRect(ctx, iconX + 3, iconY + 3, iconSize - 6, iconSize - 6, 4); ctx.clip();
    const icon = icons[index];
    if (icon && icon.width > 0) {
      ctx.fillStyle = COLORS.paperLight; ctx.fillRect(iconX + 3, iconY + 3, iconSize - 6, iconSize - 6);
      ctx.drawImage(icon, iconX + 3, iconY + 3, iconSize - 6, iconSize - 6);
    } else {
      ctx.fillStyle = color; ctx.fillRect(iconX + 3, iconY + 3, iconSize - 6, iconSize - 6);
      ctx.fillStyle = COLORS.paperLight; ctx.font = font(18, 700); ctx.textAlign = "center"; ctx.textBaseline = "middle";
      ctx.fillText(Array.from(name)[0] ?? "?", iconX + iconSize / 2, iconY + iconSize / 2 + 1);
    }
    ctx.restore();
    const textX = iconX + iconSize + 16;
    const textMaxW = Math.max(40, ix + colW - textX - 8);
    ctx.textAlign = "left"; ctx.textBaseline = "alphabetic"; ctx.font = font(20, 600); ctx.fillStyle = COLORS.ink;
    ctx.fillText(ellipsize(ctx, name, textMaxW), textX, iy + 20);
    if (typeof item.quantity === "number" && item.quantity > 0)
      drawPixelText(ctx, `×${item.quantity}`, textX, iy + 29, 2, COLORS.muted);
    pixelDotsH(ctx, ix, ix + colW - 8, iy + rowH - 5, 3, 5, "rgba(98,139,76,0.32)");
  });

  if (layout.overflowCount > 0) {
    const noteY = Math.min(FOOTER_TOP - 14, rowsTop + Math.ceil(items.length / 2) * rowH + 22);
    ctx.textAlign = "center"; ctx.textBaseline = "alphabetic";
    ctx.font = font(16, 600); ctx.fillStyle = COLORS.muted;
    ctx.fillText(`... 还有 ${layout.overflowCount} 种`, W / 2, noteY);
    ctx.textAlign = "left";
  }
}

// ---------------------------------------------------------------------------
// Footer: tagline + QR code
// ---------------------------------------------------------------------------

async function drawFooter(ctx: Ctx, data: ArcadeShareCardData) {
  const top = FOOTER_TOP;
  pixelDotsH(ctx, MARGIN, W - MARGIN, top, 4, 6, COLORS.sage);

  drawBitmap(ctx, SPARKLE, MARGIN, top + 26, 4, COLORS.sageDeep);
  ctx.textAlign = "left"; ctx.textBaseline = "alphabetic";
  ctx.font = font(26, 700); ctx.fillStyle = COLORS.ink;
  ctx.fillText("发现你身边的音游机厅", MARGIN + 32, top + 48);
  ctx.font = font(16, 500); ctx.fillStyle = COLORS.muted;
  const info = ["Arcadegent", "机台检索", "路线建议", data.updatedDate ? `更新于 ${data.updatedDate}` : ""].filter(Boolean).join(" · ");
  ctx.fillText(ellipsize(ctx, info, 520), MARGIN + 32, top + 80);

  // QR code (right side, clear of the footer rule)
  const qrSize = 100;
  const qrX = W - MARGIN - qrSize;
  const qrY = top + 18;
  const origin = typeof window !== "undefined" ? window.location.origin : "";
  const qrUrl = data.sourceUrl?.trim()
    || (origin ? `${origin}/arcade/${data.shopId ?? ""}` : "");
  if (!qrUrl) {
    return;
  }
  drawPixelPanel(ctx, qrX - 6, qrY - 6, qrSize + 12, qrSize + 12, {
    step: 4, border: 3, borderColor: COLORS.sageDeep, fill: COLORS.paperLight,
  });
  const drawn = await drawQrOnCanvas(ctx, qrUrl, qrX, qrY, qrSize, {
    dark: COLORS.ink, light: COLORS.paperLight, quietZone: 1,
  });
  if (!drawn) {
    // Never fake a QR block: leave the panel blank and drop the hint.
    return;
  }
  // Hint sits left of the code so the QR stays clear of the frame edge.
  ctx.textAlign = "right"; ctx.textBaseline = "middle"; ctx.font = font(13, 600); ctx.fillStyle = COLORS.sageDeep;
  ctx.fillText("扫码查看", qrX - 18, qrY + qrSize / 2 - 10);
  ctx.fillText("机厅详情", qrX - 18, qrY + qrSize / 2 + 10);
}

// ---------------------------------------------------------------------------
// Main export
// ---------------------------------------------------------------------------

export async function renderArcadeShareCard(canvas: HTMLCanvasElement, data: ArcadeShareCardData): Promise<void> {
  canvas.width = SHARE_CARD_WIDTH;
  canvas.height = SHARE_CARD_HEIGHT;
  const ctx = canvas.getContext("2d");
  if (!ctx) throw new Error("当前浏览器不支持 Canvas 2D");

  const layout = computeCardLayout(ctx, data);
  const [logo, ...icons] = await Promise.all([
    loadImage(BRAND_ICON_URL),
    ...layout.visibleTitles.map((item) => loadImage(resolveTitleIconUrl(item.title_name)))
  ]);

  ctx.imageSmoothingEnabled = true;
  ctx.imageSmoothingQuality = "high";

  drawBackground(ctx);
  drawWatermark(ctx, data);
  drawHeader(ctx, data, logo);
  drawChips(ctx, data, layout.chipsTop);
  drawTitle(ctx, layout.title, layout.titleTop);
  drawMeta(ctx, layout.metaRows, layout.metaTop);
  drawStats(ctx, data, layout.statsTop);
  drawMachines(ctx, data, icons, layout);
  await drawFooter(ctx, data);
}
