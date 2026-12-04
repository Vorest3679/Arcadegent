import { useEffect, useState } from "react";
import { resolveTitleIconUrl } from "@/lib/titleIcons";
import { cn } from "@/lib/utils";
import type { ArcadeTitleSummary } from "@/types";

const TILE_SIZES = {
  sm: "size-7",
  md: "size-8",
  lg: "size-10"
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
  className?: string;
};

export function ArcadeTitleIcon({
  titleName,
  quantity,
  size = "md",
  showQuantityBadge = false,
  fallbackStyle = "tile",
  className
}: ArcadeTitleIconProps) {
  const [failed, setFailed] = useState(false);
  const src = resolveTitleIconUrl(titleName);
  const label = titleName?.trim() || "未知机种";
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
          className={cn(
            "inline-flex h-8 max-w-44 items-center gap-1 rounded-lg border bg-muted/80 px-2 text-xs font-medium text-foreground",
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
        className={cn(
          "relative inline-flex shrink-0 items-center justify-center rounded-lg border border-primary/20 bg-accent/70 text-xs font-semibold tracking-tight text-primary",
          TILE_SIZES[size],
          className
        )}
      >
        {titleMonogram(label)}
        {showQuantityBadge && hasQty ? (
          <span className="absolute -right-1 -bottom-1 flex min-w-4 items-center justify-center rounded-full bg-primary px-1 text-[10px] leading-4 font-semibold text-primary-foreground ring-2 ring-card">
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
      className={cn("relative inline-flex shrink-0", TILE_SIZES[size], className)}
    >
      <span className="size-full overflow-hidden rounded-lg border border-border/80 bg-white shadow-xs">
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
        <span className="absolute -right-1 -bottom-1 flex min-w-4 items-center justify-center rounded-full bg-primary px-1 text-[10px] leading-4 font-semibold text-primary-foreground ring-2 ring-card">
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
  className?: string;
};

export function ArcadeTitleStrip({
  titles,
  arcadeCount = 0,
  maxVisible = 10,
  size = "md",
  className
}: ArcadeTitleStripProps) {
  const list = titles ?? [];

  if (list.length === 0) {
    if (arcadeCount > 0) {
      return (
        <span className={cn("inline-flex items-center rounded-md bg-muted px-2 py-0.5 text-xs text-muted-foreground", className)}>
          机种 {arcadeCount}
        </span>
      );
    }
    return (
      <span className={cn("text-xs text-muted-foreground", className)}>暂无机台</span>
    );
  }

  const visible = list.slice(0, maxVisible);
  const overflow = list.slice(maxVisible);
  const overflowTooltip = overflow.map((item) => item.title_name).join("、");

  return (
    <div className={cn("flex flex-wrap items-center gap-2", className)} data-testid="arcade-title-strip">
      {visible.map((item) => (
        <ArcadeTitleIcon
          key={item.title_name}
          titleName={item.title_name}
          quantity={item.quantity}
          size={size}
          showQuantityBadge
          fallbackStyle="chip"
        />
      ))}
      {overflow.length > 0 ? (
        <span
          title={overflowTooltip}
          className="inline-flex h-8 items-center rounded-lg border bg-muted/70 px-2 text-xs font-medium text-muted-foreground"
        >
          +{overflow.length}
        </span>
      ) : null}
    </div>
  );
}
