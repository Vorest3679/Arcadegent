import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Check, Copy, Download, ImageDown, Link2, LoaderCircle, Share2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle
} from "@/components/ui/dialog";
import { copyTextToClipboard } from "@/lib/clipboard";
import {
  renderArcadeShareCard,
  SHARE_CARD_HEIGHT,
  SHARE_CARD_WIDTH,
  type ArcadeShareCardData
} from "@/lib/share/arcadeShareCard";
import type { ArcadeTitleSummary } from "@/types";

type ArcadeShareCardDialogProps = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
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
};

type PreviewState =
  | { status: "rendering" }
  | { status: "ready"; url: string; blob: Blob; bytes: number }
  | { status: "error"; message: string };

type Feedback = { tone: "success" | "error"; text: string } | null;

function canvasToBlob(canvas: HTMLCanvasElement): Promise<Blob> {
  return new Promise((resolve, reject) => {
    canvas.toBlob((blob) => {
      if (blob) {
        resolve(blob);
        return;
      }
      reject(new Error("图片编码失败，请重试"));
    }, "image/png");
  });
}

function formatBytes(bytes: number): string {
  if (bytes >= 1024 * 1024) {
    return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  }
  return `${Math.max(1, Math.round(bytes / 1024))} KB`;
}

function downloadBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 4000);
}

async function copyImageToClipboard(blob: Blob): Promise<boolean> {
  try {
    if (!navigator.clipboard?.write || typeof ClipboardItem === "undefined") {
      return false;
    }
    await navigator.clipboard.write([new ClipboardItem({ "image/png": blob })]);
    return true;
  } catch {
    return false;
  }
}

export function ArcadeShareCardDialog({
  open,
  onOpenChange,
  shopId,
  name,
  regionLabel,
  address,
  kindCount,
  totalMachines,
  priceText,
  openingHours,
  titles,
  mapped,
  updatedDate
}: ArcadeShareCardDialogProps) {
  const [preview, setPreview] = useState<PreviewState>({ status: "rendering" });
  const [feedback, setFeedback] = useState<Feedback>(null);
  const feedbackTimerRef = useRef<number | null>(null);

  const filename = `arcadegent-${shopId ?? "arcade"}.png`;
  const shareUrl = typeof window !== "undefined" ? window.location.href : "";

  const cardData = useMemo<ArcadeShareCardData>(
    () => ({
      shopId,
      name,
      regionLabel,
      address,
      kindCount,
      totalMachines,
      priceText,
      openingHours,
      titles,
      mapped,
      updatedDate,
      sourceUrl: typeof window !== "undefined" ? window.location.href : null
    }),
    [address, kindCount, mapped, name, openingHours, priceText, regionLabel, shopId, titles, totalMachines, updatedDate]
  );
  // Parent re-renders can recreate arrays (e.g. openingHours); re-render the
  // bitmap only when the actual card content changes.
  const cardDataKey = useMemo(() => JSON.stringify(cardData), [cardData]);
  const cardDataRef = useRef(cardData);
  cardDataRef.current = cardData;

  useEffect(() => {
    if (!open) {
      return;
    }

    let cancelled = false;
    let objectUrl: string | null = null;
    setPreview({ status: "rendering" });
    setFeedback(null);

    async function render() {
      try {
        await document.fonts?.ready;
        const canvas = document.createElement("canvas");
        await renderArcadeShareCard(canvas, cardDataRef.current);
        const blob = await canvasToBlob(canvas);
        if (cancelled) {
          return;
        }
        objectUrl = URL.createObjectURL(blob);
        setPreview({ status: "ready", url: objectUrl, blob, bytes: blob.size });
      } catch (err) {
        if (!cancelled) {
          setPreview({
            status: "error",
            message: err instanceof Error ? err.message : "生成分享卡片失败，请重试"
          });
        }
      }
    }

    void render();
    return () => {
      cancelled = true;
      if (objectUrl) {
        URL.revokeObjectURL(objectUrl);
      }
    };
  }, [cardDataKey, open]);

  useEffect(() => () => {
    if (feedbackTimerRef.current !== null) {
      window.clearTimeout(feedbackTimerRef.current);
    }
  }, []);

  const showFeedback = useCallback((next: Feedback) => {
    setFeedback(next);
    if (feedbackTimerRef.current !== null) {
      window.clearTimeout(feedbackTimerRef.current);
    }
    feedbackTimerRef.current = window.setTimeout(() => setFeedback(null), 2400);
  }, []);

  const readyPreview = preview.status === "ready" ? preview : null;
  const shareFile = useMemo(() => {
    if (!readyPreview) {
      return null;
    }
    return new File([readyPreview.blob], filename, { type: "image/png" });
  }, [filename, readyPreview]);

  const canNativeShare = useMemo(() => {
    if (!shareFile || typeof navigator === "undefined" || typeof navigator.canShare !== "function") {
      return false;
    }
    try {
      return navigator.canShare({ files: [shareFile] });
    } catch {
      return false;
    }
  }, [shareFile]);

  const handleDownload = useCallback(() => {
    if (!readyPreview) {
      return;
    }
    downloadBlob(readyPreview.blob, filename);
    showFeedback({ tone: "success", text: "已保存图片" });
  }, [filename, readyPreview, showFeedback]);

  const handleCopyImage = useCallback(async () => {
    if (!readyPreview) {
      return;
    }
    const ok = await copyImageToClipboard(readyPreview.blob);
    showFeedback(
      ok
        ? { tone: "success", text: "图片已复制到剪贴板" }
        : { tone: "error", text: "当前浏览器不支持复制图片，请使用「保存图片」" }
    );
  }, [readyPreview, showFeedback]);

  const handleNativeShare = useCallback(async () => {
    if (!shareFile) {
      return;
    }
    try {
      await navigator.share({
        files: [shareFile],
        title: `${name} · Arcadegent 分享卡片`,
        text: shareUrl
      });
    } catch (err) {
      if (!(err instanceof DOMException && err.name === "AbortError")) {
        showFeedback({ tone: "error", text: "系统分享不可用，请保存图片后手动分享" });
      }
    }
  }, [name, shareFile, shareUrl, showFeedback]);

  const handleCopyLink = useCallback(async () => {
    const ok = await copyTextToClipboard(shareUrl);
    showFeedback(ok
      ? { tone: "success", text: "机厅链接已复制" }
      : { tone: "error", text: "复制链接失败" });
  }, [shareUrl, showFeedback]);

  const busy = preview.status === "rendering";

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        className="max-h-[92dvh] max-w-[min(96vw,64rem)] gap-0 overflow-y-auto p-0 sm:max-w-[min(92vw,58rem)]"
        data-testid="arcade-share-card-dialog"
      >
        <div className="grid gap-0 sm:grid-cols-[minmax(0,22rem)_minmax(0,1fr)]">
          <div className="flex items-center justify-center bg-[#EAE1CE] p-3 sm:p-6">
            <div className="w-full max-w-[21rem]">
              {preview.status === "ready" ? (
                <img
                  src={preview.url}
                  alt={`${name} 分享卡片预览`}
                  width={SHARE_CARD_WIDTH}
                  height={SHARE_CARD_HEIGHT}
                  className="mx-auto h-auto max-h-[38dvh] w-auto rounded-xl border shadow-md sm:max-h-none sm:w-full"
                  data-testid="arcade-share-card-preview"
                />
              ) : preview.status === "error" ? (
                <div className="flex aspect-[3/4] w-full flex-col items-center justify-center gap-3 rounded-xl border bg-card p-6 text-center">
                  <p className="text-sm font-medium text-destructive">卡片渲染失败</p>
                  <p className="text-xs text-muted-foreground">{preview.message}</p>
                  <Button type="button" size="sm" variant="outline" onClick={() => onOpenChange(false)}>
                    关闭后重试
                  </Button>
                </div>
              ) : (
                <div
                  className="flex aspect-[3/4] w-full flex-col items-center justify-center gap-3 rounded-xl border bg-card"
                  aria-busy="true"
                  data-testid="arcade-share-card-rendering"
                >
                  <LoaderCircle className="size-6 animate-spin text-primary" aria-hidden="true" />
                  <span className="text-xs text-muted-foreground">正在渲染分享卡片…</span>
                </div>
              )}
            </div>
          </div>

          <div className="flex flex-col gap-4 p-4 sm:gap-5 sm:p-6">
            <DialogHeader className="pr-8">
              <DialogTitle>分享机厅卡片</DialogTitle>
              <DialogDescription>
                一张 {SHARE_CARD_WIDTH} × {SHARE_CARD_HEIGHT} 的方形卡片，保存后可直接发到聊天或社交平台。
              </DialogDescription>
            </DialogHeader>

            <dl className="grid grid-cols-2 gap-px overflow-hidden rounded-xl border bg-border/60 text-xs">
              <div className="bg-[#FBF6EA] px-3 py-2">
                <dt className="text-muted-foreground">尺寸</dt>
                <dd className="mt-0.5 font-medium text-foreground">
                  {SHARE_CARD_WIDTH} × {SHARE_CARD_HEIGHT}
                </dd>
              </div>
              <div className="bg-[#FBF6EA] px-3 py-2">
                <dt className="text-muted-foreground">格式</dt>
                <dd className="mt-0.5 font-medium text-foreground">PNG</dd>
              </div>
              <div className="bg-[#FBF6EA] px-3 py-2">
                <dt className="text-muted-foreground">渲染状态</dt>
                <dd className="mt-0.5 font-medium text-foreground">
                  {preview.status === "ready" ? "已生成" : preview.status === "error" ? "失败" : "渲染中…"}
                </dd>
              </div>
              <div className="bg-[#FBF6EA] px-3 py-2">
                <dt className="text-muted-foreground">文件大小</dt>
                <dd className="mt-0.5 font-medium text-foreground">
                  {preview.status === "ready" ? formatBytes(preview.bytes) : "—"}
                </dd>
              </div>
            </dl>

            <p className="hidden text-xs leading-5 text-muted-foreground sm:block">
              卡片包含机厅名称、地区与地址、机台数量、参考币价和主打机台，右下角附带 Arcadegent 唱片标记。
            </p>

            <div className="mt-auto grid gap-2">
              <p
                className="min-h-4 text-center text-xs text-muted-foreground"
                aria-live="polite"
                data-testid="arcade-share-card-feedback"
              >
                {feedback ? (
                  <span className={feedback.tone === "error" ? "text-destructive" : "inline-flex items-center gap-1 text-primary"}>
                    {feedback.tone === "success" ? <Check className="size-3" aria-hidden="true" /> : null}
                    {feedback.text}
                  </span>
                ) : null}
              </p>
              <Button
                type="button"
                className="w-full rounded-xl"
                disabled={!readyPreview}
                onClick={handleDownload}
                data-testid="arcade-share-card-download"
              >
                {busy ? (
                  <LoaderCircle className="animate-spin" aria-hidden="true" />
                ) : (
                  <Download aria-hidden="true" />
                )}
                {busy ? "正在生成…" : "保存图片"}
              </Button>
              <div className="grid grid-cols-2 gap-2">
                <Button
                  type="button"
                  variant="outline"
                  className="rounded-xl bg-card"
                  disabled={!readyPreview}
                  onClick={() => void handleCopyImage()}
                  data-testid="arcade-share-card-copy-image"
                >
                  <ImageDown aria-hidden="true" />
                  复制图片
                </Button>
                {canNativeShare ? (
                  <Button
                    type="button"
                    variant="outline"
                    className="rounded-xl bg-card"
                    onClick={() => void handleNativeShare()}
                  >
                    <Share2 aria-hidden="true" />
                    系统分享
                  </Button>
                ) : (
                  <Button
                    type="button"
                    variant="outline"
                    className="rounded-xl bg-card"
                    disabled={!readyPreview}
                    onClick={() => void handleCopyLink()}
                  >
                    <Link2 aria-hidden="true" />
                    复制链接
                  </Button>
                )}
              </div>
            </div>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
