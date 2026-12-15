import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Check, Download, ImageDown, Link2, LoaderCircle, Share2 } from "lucide-react";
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
  | { status: "ready"; url: string; blob: Blob }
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
  const objectUrlRef = useRef<string | null>(null);

  const filename = `arcadegent-${shopId ?? "arcade"}.png`;
  const shareUrl =
    typeof window !== "undefined"
      ? shopId !== null
        ? `${window.location.origin}/arcade/${encodeURIComponent(String(shopId))}`
        : `${window.location.origin}${window.location.pathname}`
      : "";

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
      sourceUrl: shareUrl || null
    }),
    [address, kindCount, mapped, name, openingHours, priceText, regionLabel, shareUrl, shopId, titles, totalMachines, updatedDate]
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
        const url = URL.createObjectURL(blob);
        // Replace (and release) the previous bitmap only after the new one is
        // ready, so the closing dialog keeps a valid image during its exit
        // animation instead of pointing at a revoked URL.
        if (objectUrlRef.current) {
          URL.revokeObjectURL(objectUrlRef.current);
        }
        objectUrlRef.current = url;
        setPreview({ status: "ready", url, blob });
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
    };
  }, [cardDataKey, open]);

  useEffect(() => () => {
    if (objectUrlRef.current) {
      URL.revokeObjectURL(objectUrlRef.current);
    }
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

  // Keep the button label stable: decide by API presence, not by whether the
  // bitmap finished rendering (which would flash "copy link" -> "system share").
  const canNativeShare = typeof navigator !== "undefined" && typeof navigator.share === "function";

  const canShareFiles = useMemo(() => {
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
    if (typeof navigator === "undefined" || typeof navigator.share !== "function") {
      return;
    }
    try {
      if (shareFile && canShareFiles) {
        await navigator.share({
          files: [shareFile],
          title: `${name} · Arcadegent 分享卡片`,
          text: shareUrl
        });
        return;
      }
      await navigator.share({
        title: `${name} · Arcadegent 分享卡片`,
        text: shareUrl
      });
    } catch (err) {
      if (!(err instanceof DOMException && err.name === "AbortError")) {
        showFeedback({ tone: "error", text: "系统分享不可用，请保存图片后手动分享" });
      }
    }
  }, [canShareFiles, name, shareFile, shareUrl, showFeedback]);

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
        className="max-h-[92dvh] w-[calc(100%-2rem)] max-w-md gap-0 overflow-y-auto p-0"
        data-testid="arcade-share-card-dialog"
      >
        <div className="flex flex-col">
          <DialogHeader className="px-4 pt-4 pb-4 pr-12">
            <DialogTitle className="text-base">分享机厅卡片</DialogTitle>
            <DialogDescription className="sr-only">生成并分享机厅卡片图片</DialogDescription>
          </DialogHeader>
          <div className="flex items-center justify-center bg-[#EAE1CE] p-4">
            <div className="w-full max-w-[24rem]">
              {preview.status === "ready" ? (
                <img
                  src={preview.url}
                  alt={`${name} 分享卡片预览`}
                  width={SHARE_CARD_WIDTH}
                  height={SHARE_CARD_HEIGHT}
                  className="mx-auto h-auto w-full rounded-xl border shadow-md"
                  data-testid="arcade-share-card-preview"
                />
              ) : preview.status === "error" ? (
                <div className="flex aspect-square w-full flex-col items-center justify-center gap-3 rounded-xl border bg-card p-6 text-center">
                  <p className="text-sm font-medium text-destructive">卡片渲染失败</p>
                  <p className="text-xs text-muted-foreground">{preview.message}</p>
                  <Button type="button" size="sm" variant="outline" onClick={() => onOpenChange(false)}>
                    关闭后重试
                  </Button>
                </div>
              ) : (
                <div
                  className="flex aspect-square w-full flex-col items-center justify-center gap-3 rounded-xl border bg-card"
                  aria-busy="true"
                  data-testid="arcade-share-card-rendering"
                >
                  <LoaderCircle className="size-6 animate-spin text-primary" aria-hidden="true" />
                  <span className="text-xs text-muted-foreground">正在渲染分享卡片…</span>
                </div>
              )}
            </div>
          </div>

          <div className="flex flex-col gap-3 p-4">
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
                  onClick={() => void handleCopyLink()}
                >
                  <Link2 aria-hidden="true" />
                  复制链接
                </Button>
              )}
            </div>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
