import { buildUrl } from "../../api/http";
import type { ChatImageAttachment, ChatImageInputConfig, ImageMimeType, PendingChatImage } from "../../types";

export const DEFAULT_IMAGE_LIMITS: ChatImageInputConfig = {
  max_count: 4,
  max_bytes: 4 * 1024 * 1024,
  max_total_bytes: 12 * 1024 * 1024,
  allowed_mime_types: ["image/png", "image/jpeg", "image/webp", "image/gif"],
  allow_url: true
};

const MAX_IMAGE_URL_CHARS = 2048;
// 1080p bounding box (orientation-agnostic: 1920x1080 landscape or 1080x1920 portrait).
const MAX_LONG_EDGE_PX = 1920;
const MAX_SHORT_EDGE_PX = 1080;
const FALLBACK_LONG_EDGE_PX = 1280;
const FALLBACK_SHORT_EDGE_PX = 720;
const COMPRESS_TRIGGER_BYTES = 512 * 1024;
const PRIMARY_QUALITY = 0.85;
const FALLBACK_QUALITY = 0.72;

const SAFE_DATA_URL_RE = /^data:(image\/(?:png|jpeg|webp|gif));base64,([A-Za-z0-9+/=]+)$/i;
const SAFE_REPLAY_IMAGE_PATH_RE =
  /^\/api\/chat\/sessions\/[A-Za-z0-9_-]{1,64}\/images\/[A-Za-z0-9_-]{1,64}$/;
const EXTENSION_TO_MIME: Record<string, ImageMimeType> = {
  png: "image/png",
  jpg: "image/jpeg",
  jpeg: "image/jpeg",
  webp: "image/webp",
  gif: "image/gif"
};

function makeImageId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return `img_${crypto.randomUUID().replace(/-/g, "").slice(0, 12)}`;
  }
  return `img_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 8)}`;
}

export function isSafeReplayImagePath(path: string): boolean {
  return SAFE_REPLAY_IMAGE_PATH_RE.test(path.trim());
}

export function isSafeRenderableImageUrl(url: string): boolean {
  const trimmed = url.trim();
  if (!trimmed) {
    return false;
  }
  if (SAFE_DATA_URL_RE.test(trimmed) || SAFE_REPLAY_IMAGE_PATH_RE.test(trimmed)) {
    return true;
  }
  if (!trimmed.toLowerCase().startsWith("https://") || trimmed.length > MAX_IMAGE_URL_CHARS) {
    return false;
  }
  try {
    const parsed = new URL(trimmed);
    return parsed.protocol === "https:" && Boolean(parsed.hostname) && !parsed.username && !parsed.password;
  } catch {
    return false;
  }
}

export type RenderableImage = {
  src: string;
  isReplay: boolean;
};

export function resolveRenderableImage(image: ChatImageAttachment): RenderableImage | null {
  const rawUrl = (image.url ?? "").trim();
  if (rawUrl && SAFE_DATA_URL_RE.test(rawUrl)) {
    return { src: rawUrl, isReplay: false };
  }
  const rawReplay = (image.replay_url ?? "").trim();
  if (rawReplay && SAFE_REPLAY_IMAGE_PATH_RE.test(rawReplay)) {
    return { src: buildUrl(rawReplay), isReplay: true };
  }
  if (rawUrl && SAFE_REPLAY_IMAGE_PATH_RE.test(rawUrl)) {
    return { src: buildUrl(rawUrl), isReplay: true };
  }
  if (rawUrl && isSafeRenderableImageUrl(rawUrl)) {
    return { src: rawUrl, isReplay: false };
  }
  return null;
}

export function estimateDataUrlBytes(dataUrl: string): number {
  const comma = dataUrl.indexOf(",");
  if (comma < 0) {
    return 0;
  }
  const b64 = dataUrl.slice(comma + 1);
  if (!b64) {
    return 0;
  }
  const padding = b64.endsWith("==") ? 2 : b64.endsWith("=") ? 1 : 0;
  return Math.max(0, Math.floor((b64.length * 3) / 4) - padding);
}

export function formatImageByteSize(bytes?: number | null): string | null {
  if (typeof bytes !== "number" || !Number.isFinite(bytes) || bytes <= 0) {
    return null;
  }
  if (bytes >= 1024 * 1024) {
    return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  }
  return `${Math.max(1, Math.round(bytes / 1024))} KB`;
}

export function imageSummaryLabel(count: number): string {
  return count <= 1 ? "[图片]" : `[${count} 张图片]`;
}

export function toWireImages(images: PendingChatImage[]): ChatImageAttachment[] {
  return images.map(({ id: _id, ...rest }) => rest);
}

function resolveFileMime(file: File, allowed: ReadonlySet<string>): ImageMimeType | null {
  const declared = file.type.trim().toLowerCase();
  if (allowed.has(declared)) {
    return declared as ImageMimeType;
  }
  if (!declared && file.name) {
    const ext = file.name.split(".").pop()?.toLowerCase() ?? "";
    const inferred = EXTENSION_TO_MIME[ext];
    if (inferred && allowed.has(inferred)) {
      return inferred;
    }
  }
  return null;
}

function readBlobAsDataUrl(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      if (typeof reader.result === "string") {
        resolve(reader.result);
      } else {
        reject(new Error("无法读取图片内容。"));
      }
    };
    reader.onerror = () => reject(new Error("读取图片失败，请重试。"));
    reader.readAsDataURL(blob);
  });
}

function loadImageElement(src: string): Promise<HTMLImageElement | null> {
  return new Promise((resolve) => {
    if (typeof Image === "undefined") {
      resolve(null);
      return;
    }
    const img = new Image();
    img.onload = () => resolve(img);
    img.onerror = () => resolve(null);
    img.src = src;
  });
}

function encodeCanvasImage(
  img: HTMLImageElement,
  options: {
    maxLongEdge: number;
    maxShortEdge: number;
    quality: number;
    sourceMime: ImageMimeType;
    allowed: ReadonlySet<string>;
  }
): { dataUrl: string; mime: ImageMimeType; width: number; height: number } | null {
  const { maxLongEdge, maxShortEdge, quality, sourceMime, allowed } = options;
  if (typeof document === "undefined") {
    return null;
  }
  const naturalWidth = img.naturalWidth || img.width;
  const naturalHeight = img.naturalHeight || img.height;
  if (!naturalWidth || !naturalHeight) {
    return null;
  }
  const longEdge = Math.max(naturalWidth, naturalHeight);
  const shortEdge = Math.min(naturalWidth, naturalHeight);
  const scale = Math.min(1, maxLongEdge / longEdge, maxShortEdge / shortEdge);
  const width = Math.max(1, Math.round(naturalWidth * scale));
  const height = Math.max(1, Math.round(naturalHeight * scale));

  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  const ctx = canvas.getContext("2d");
  if (!ctx) {
    return null;
  }

  const preferWebp = allowed.has("image/webp");
  if (preferWebp) {
    ctx.clearRect(0, 0, width, height);
    ctx.drawImage(img, 0, 0, width, height);
    const webpUrl = canvas.toDataURL("image/webp", quality);
    if (webpUrl.startsWith("data:image/webp;base64,")) {
      return { dataUrl: webpUrl, mime: "image/webp", width, height };
    }
  }

  if (allowed.has("image/jpeg")) {
    // Fill white background before JPEG export so transparent PNGs do not turn black.
    if (sourceMime === "image/png") {
      ctx.fillStyle = "#ffffff";
      ctx.fillRect(0, 0, width, height);
    }
    ctx.drawImage(img, 0, 0, width, height);
    const jpegUrl = canvas.toDataURL("image/jpeg", quality);
    if (jpegUrl.startsWith("data:image/jpeg;base64,")) {
      return { dataUrl: jpegUrl, mime: "image/jpeg", width, height };
    }
  }

  return null;
}

export async function prepareImageFile(
  file: File,
  limits: ChatImageInputConfig = DEFAULT_IMAGE_LIMITS
): Promise<PendingChatImage> {
  const allowed = new Set(limits.allowed_mime_types);
  const mime = resolveFileMime(file, allowed);
  if (!mime) {
    throw new Error("仅支持 PNG、JPEG、WebP、GIF 格式的图片。");
  }

  const originalDataUrl = await readBlobAsDataUrl(file);
  const originalBytes = estimateDataUrlBytes(originalDataUrl) || file.size;
  const loaded = await loadImageElement(originalDataUrl);
  // In a browser environment, Image decoding must succeed; reject truncated or
  // corrupted files instead of forwarding unusable Base64 data.
  if (typeof Image !== "undefined" && (loaded === null || loaded.naturalWidth <= 0 || loaded.naturalHeight <= 0)) {
    throw new Error("图片文件已损坏或无法解析，请重新选择图片。");
  }
  const originalWidth = loaded?.naturalWidth || null;
  const originalHeight = loaded?.naturalHeight || null;

  let finalDataUrl = originalDataUrl;
  let finalMime: ImageMimeType = mime;
  let finalBytes = originalBytes;
  let finalWidth = originalWidth;
  let finalHeight = originalHeight;

  // Downscale static images exceeding 1080p (1920x1080 / 1080x1920) or large
  // payloads to WebP on the client before upload; keep GIFs untouched.
  const longEdge = Math.max(originalWidth ?? 0, originalHeight ?? 0);
  const shortEdge = Math.min(originalWidth ?? 0, originalHeight ?? 0);
  const exceedsMaxResolution = longEdge > MAX_LONG_EDGE_PX || shortEdge > MAX_SHORT_EDGE_PX;
  const shouldCompress =
    mime !== "image/gif"
    && loaded !== null
    && (
      exceedsMaxResolution
      || originalBytes > COMPRESS_TRIGGER_BYTES
      || originalBytes > limits.max_bytes
    );

  if (shouldCompress && loaded !== null) {
    const primary = encodeCanvasImage(loaded, {
      maxLongEdge: MAX_LONG_EDGE_PX,
      maxShortEdge: MAX_SHORT_EDGE_PX,
      quality: PRIMARY_QUALITY,
      sourceMime: mime,
      allowed
    });
    if (primary) {
      const candidateBytes = estimateDataUrlBytes(primary.dataUrl);
      const mustUseCandidate = exceedsMaxResolution || originalBytes > limits.max_bytes;
      if (mustUseCandidate || (candidateBytes > 0 && candidateBytes < originalBytes)) {
        finalDataUrl = primary.dataUrl;
        finalMime = primary.mime;
        finalBytes = candidateBytes;
        finalWidth = primary.width;
        finalHeight = primary.height;
      }
    }

    if (finalBytes > limits.max_bytes) {
      const secondary = encodeCanvasImage(loaded, {
        maxLongEdge: FALLBACK_LONG_EDGE_PX,
        maxShortEdge: FALLBACK_SHORT_EDGE_PX,
        quality: FALLBACK_QUALITY,
        sourceMime: mime,
        allowed
      });
      if (secondary) {
        const secondaryBytes = estimateDataUrlBytes(secondary.dataUrl);
        if (secondaryBytes > 0 && secondaryBytes < finalBytes) {
          finalDataUrl = secondary.dataUrl;
          finalMime = secondary.mime;
          finalBytes = secondaryBytes;
          finalWidth = secondary.width;
          finalHeight = secondary.height;
        }
      }
    }
  }

  if (finalBytes <= 0) {
    throw new Error("图片内容为空，请重新选择。");
  }
  if (finalBytes > limits.max_bytes) {
    const limitLabel = formatImageByteSize(limits.max_bytes) ?? "上限";
    throw new Error(`单张图片不能超过 ${limitLabel}，请压缩后重试。`);
  }
  if (!SAFE_DATA_URL_RE.test(finalDataUrl)) {
    throw new Error("图片编码格式不受支持，请重试。");
  }

  const safeName = (file.name || "image").replace(/[\x00-\x1f\x7f/\\]+/g, " ").trim().slice(0, 128) || "image";
  return {
    id: makeImageId(),
    url: finalDataUrl,
    name: safeName,
    mime_type: finalMime,
    size_bytes: finalBytes,
    width: finalWidth,
    height: finalHeight
  };
}

export function totalImageBytes(images: ReadonlyArray<{ size_bytes?: number | null }>): number {
  return images.reduce((sum, item) => sum + (typeof item.size_bytes === "number" && item.size_bytes > 0 ? item.size_bytes : 0), 0);
}
