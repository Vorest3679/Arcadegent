import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { resolveTitleIconUrl } from "@/lib/arcade/titleIcons";
import { cn } from "@/lib/utils";
import type { ArcadeTitleSummary } from "@/types";
import { isMatchingTitle, orderTitlesWithHighlightFirst } from "@/lib/arcade/browserUtils";

const TILE_SIZES = {
  xs: "size-5",
  sm: "size-7",
  md: "size-8",
  lg: "size-11"
} as const;

function titleMonogram(titleName?: string | null): string {
  const cleaned = titleName?.trim();
  if (!cleaned) {
    return "?";
  }
  const asciiWords = cleaned.match(/[A-Za-z0-9]+/g);
  if (asciiWords && asciiWords.length >= 2 && /^[A-Za-z0-9]/.test(cleaned)) {
    return `${asciiWords[0][0]}${asciiWords[1][0]}`.toUpperCase();
  }
  return Array.from(cleaned).slice(0, 2).join("").toUpperCase();
}

type ArcadeTitleIconProps = {
  titleName?: string | null;
  quantity?: number | null;
  size?: keyof typeof TILE_SIZES;
  showQuantityBadge?: boolean;
  fallbackStyle?: "tile" | "chip";
  highlighted?: boolean;
  className?: string;
};

export function ArcadeTitleIcon({
  titleName,
  quantity,
  size = "md",
  showQuantityBadge = false,
  fallbackStyle = "tile",
  highlighted = false,
  className
}: ArcadeTitleIconProps) {
  const [failed, setFailed] = useState(false);
  const src = resolveTitleIconUrl(titleName);
  const label = titleName?.trim() || "未知游戏种类";
  const hasQty = typeof quantity === "number" && quantity > 0;
  const tooltip = hasQty ? `${label} ×${quantity}` : label;

  useEffect(() => {
    setFailed(false);
  }, [src]);

  if (!src || failed) {
    if (fallbackStyle === "chip") {
      return (
        <span
          title={tooltip}
          aria-label={tooltip}
          data-testid="arcade-title-fallback-chip"
          data-highlighted={highlighted ? "true" : undefined}
          className={cn(
            "inline-flex h-8 max-w-44 items-center gap-1 rounded-lg border px-2 text-xs font-medium text-foreground",
            highlighted
              ? "border-primary/60 bg-accent/80 ring-2 ring-primary/25"
              : "bg-muted/80",
            className
          )}
        >
          <span className="truncate">{label}</span>
          {showQuantityBadge && hasQty ? (
            <span className="shrink-0 font-semibold text-primary">×{quantity}</span>
          ) : null}
        </span>
      );
    }

    return (
      <span
        title={tooltip}
        aria-label={tooltip}
        data-testid="arcade-title-fallback-tile"
        data-highlighted={highlighted ? "true" : undefined}
        className={cn(
          "relative inline-flex shrink-0 items-center justify-center rounded-lg border border-primary/20 bg-accent/70 text-xs font-semibold tracking-tight text-primary",
          highlighted && "border-primary ring-2 ring-primary/30",
          TILE_SIZES[size],
          className
        )}
      >
        {titleMonogram(label)}
        {showQuantityBadge && hasQty ? (
          <span className="absolute -right-1 -bottom-1 flex min-w-4 items-center justify-center rounded-full border border-highlight bg-highlight-soft px-1 text-[10px] leading-4 font-semibold text-highlight-foreground ring-2 ring-card">
            {quantity}
          </span>
        ) : null}
      </span>
    );
  }

  return (
    <span
      title={tooltip}
      aria-label={tooltip}
      data-testid="arcade-title-icon"
      data-highlighted={highlighted ? "true" : undefined}
      className={cn("relative inline-flex shrink-0", TILE_SIZES[size], className)}
    >
      <span
        className={cn(
          "size-full overflow-hidden rounded-lg border bg-card shadow-xs",
          highlighted ? "border-primary ring-2 ring-primary/30" : "border-border/80"
        )}
      >
        <img
          src={src}
          alt={label}
          width={96}
          height={96}
          loading="lazy"
          decoding="async"
          onError={() => setFailed(true)}
          className="size-full object-contain"
        />
      </span>
      {showQuantityBadge && hasQty ? (
        <span className="absolute -right-1 -bottom-1 flex min-w-4 items-center justify-center rounded-full border border-highlight bg-highlight-soft px-1 text-[10px] leading-4 font-semibold text-highlight-foreground ring-2 ring-card">
          {quantity}
        </span>
      ) : null}
    </span>
  );
}

type ArcadeTitleStripProps = {
  titles?: ArcadeTitleSummary[];
  arcadeCount?: number;
  maxVisible?: number;
  size?: "sm" | "md";
  highlightedTitle?: string | null;
  className?: string;
};

export function ArcadeTitleStrip({
  titles,
  arcadeCount = 0,
  maxVisible = 10,
  size = "md",
  highlightedTitle,
  className
}: ArcadeTitleStripProps) {
  const list = orderTitlesWithHighlightFirst(titles, highlightedTitle);
  const candidates = list.slice(0, maxVisible);
  const stripKey = [
    size,
    String(maxVisible),
    String(list.length),
    ...candidates.map((item) => `${item.title_name}:${item.quantity ?? ""}`)
  ].join("|");

  const containerRef = useRef<HTMLDivElement | null>(null);
  const widthCacheRef = useRef(new Map<string, number>());
  const [visibleCount, setVisibleCount] = useState(candidates.length);
  const [lastStripKey, setLastStripKey] = useState(stripKey);

  if (stripKey !== lastStripKey) {
    // A new title set starts fully expanded so every chip can be measured before
    // the overflow pass hides whatever does not fit on one row.
    setLastStripKey(stripKey);
    setVisibleCount(candidates.length);
  }

  useLayoutEffect(() => {
    const node = containerRef.current;
    if (!node) return;

    const itemNodes = Array.from(node.querySelectorAll<HTMLElement>("[data-title-strip-item]"));
    const cache = widthCacheRef.current;

    const compute = () => {
      const available = node.clientWidth;
      if (available <= 0) return;
      const gap = Number.parseFloat(getComputedStyle(node).columnGap || "0") || 0;
      const widths = itemNodes.map((el) => {
        const key = el.dataset.titleStripItem ?? "";
        const measured = el.offsetWidth;
        if (measured > 0) {
          cache.set(key, measured);
          return measured;
        }
        return cache.get(key) ?? 0;
      });
      const overflowWidth =
        node.querySelector<HTMLElement>("[data-title-strip-overflow-measure]")?.offsetWidth ?? 32;

      let count = 0;
      let used = 0;
      for (let index = 0; index < widths.length; index += 1) {
        const nextUsed = used + (index > 0 ? gap : 0) + widths[index];
        const remaining = list.length - (index + 1);
        const reserved = remaining > 0 ? gap + overflowWidth : 0;
        if (nextUsed + reserved > available + 0.5) {
          break;
        }
        used = nextUsed;
        count = index + 1;
      }
      setVisibleCount(count);
    };

    compute();
    const observer = new ResizeObserver(compute);
    observer.observe(node);
    itemNodes.forEach((el) => observer.observe(el));
    return () => observer.disconnect();
  }, [stripKey, list.length]);

  if (list.length === 0) {
    if (arcadeCount > 0) {
      return (
        <span className={cn("inline-flex items-center rounded-md bg-muted px-2 py-0.5 text-xs text-muted-foreground", className)}>
          游戏种类 {arcadeCount}
        </span>
      );
    }
    return (
      <span className={cn("text-xs text-muted-foreground", className)}>暂无机台</span>
    );
  }

  const overflow = list.slice(visibleCount);
  const overflowTooltip = overflow.map((item) => item.title_name).join("、");
  const overflowChipClass = cn(
    "inline-flex items-center rounded-lg border bg-muted/70 px-2 text-xs font-medium text-muted-foreground",
    size === "sm" ? "h-7" : "h-8"
  );

  return (
    <div
      ref={containerRef}
      className={cn("relative flex min-w-0 flex-nowrap items-center gap-2 overflow-hidden", className)}
      data-testid="arcade-title-strip"
      data-visible-count={visibleCount}
      data-total-count={list.length}
    >
      {candidates.map((item, index) => (
        <span
          key={item.title_name}
          data-title-strip-item={`${size}:${item.title_name}:${item.quantity ?? ""}`}
          className={cn("shrink-0", index >= visibleCount && "hidden")}
        >
          <ArcadeTitleIcon
            titleName={item.title_name}
            quantity={item.quantity}
            size={size}
            showQuantityBadge
            fallbackStyle="chip"
            highlighted={isMatchingTitle(item.title_name, highlightedTitle)}
          />
        </span>
      ))}
      {overflow.length > 0 ? (
        <span title={overflowTooltip} aria-label={`还有 ${overflow.length} 个游戏种类：${overflowTooltip}`} className={overflowChipClass}>
          +{overflow.length}
        </span>
      ) : null}
      {/* Kept out of flow so the overflow chip width can be measured before it renders. */}
      <span aria-hidden="true" className={cn(overflowChipClass, "invisible absolute top-0 left-0")} data-title-strip-overflow-measure>
        +{list.length}
      </span>
    </div>
  );
}
