import { ChevronRight, Clock, Compass, Gamepad2, MapPin, RotateCcw, SearchX } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { formatShopLocationLabel } from "@/lib/arcade/regions";
import { getArcadeAnyPoint } from "@/lib/map/coords";
import { shopIdOf } from "@/lib/arcade/shopId";
import { cn } from "@/lib/utils";
import { arcadeDetailPath, isPlainLeftClick } from "@/lib/viewMode";
import type { ArcadeSummary, CountryItem } from "@/types";
import { ArcadeTitleIcon, ArcadeTitleStrip } from "./ArcadeTitleIcon";
import {
  formatDistance,
  formatOpeningHours,
  formatSourceLabel,
  getTotalMachineCount
} from "@/lib/arcade/browserUtils";
import { POPULAR_ARCADE_TITLES } from "./titleOptions";

type ArcadeResultCardProps = {
  item: ArcadeSummary;
  countries?: CountryItem[];
  highlightedTitle?: string;
  onOpenShop: (item: ArcadeSummary) => void;
};

export function ArcadeResultCard({
  item,
  countries,
  highlightedTitle,
  onOpenShop
}: ArcadeResultCardProps) {
  const mapped = Boolean(getArcadeAnyPoint(item));
  const itemId = shopIdOf(item);
  const detailHref = itemId !== null ? arcadeDetailPath(itemId) : undefined;
  const distanceText = formatDistance(item.distance_m);
  const regionText = formatShopLocationLabel(item, countries);
  const totalMachines = getTotalMachineCount(item);
  const hoursPreview = formatOpeningHours(null, item.start_time, item.end_time)[0] ?? null;
  const sourceLabel = item.source && item.source !== "bemanicn" ? formatSourceLabel(item.source) : null;
  const addressText = item.address?.trim() || (mapped ? "已精确标注地图位置" : "暂无地址");

  return (
    <a
      href={detailHref}
      onClick={(event) => {
        if (itemId === null || !isPlainLeftClick(event)) {
          return;
        }
        event.preventDefault();
        onOpenShop(item);
      }}
      data-testid={`arcade-list-item-${itemId ?? "legacy"}`}
      className={cn(
        "group relative flex flex-col gap-3 rounded-2xl border bg-card/95 p-4 text-left shadow-xs transition-all duration-200",
        "hover:-translate-y-0.5 hover:border-primary/45 hover:bg-card hover:shadow-md",
        "focus-visible:outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50",
        "sm:p-4.5"
      )}
    >
      <div className="flex flex-col gap-2.5 sm:flex-row sm:items-start sm:justify-between sm:gap-4">
        <div className="min-w-0 flex-1 grid gap-1.5">
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="truncate text-base font-semibold tracking-tight text-foreground transition-colors group-hover:text-primary">
              {item.name}
            </h3>
            {sourceLabel ? (
              <span className="inline-flex items-center rounded-md border bg-muted/70 px-1.5 py-0.5 text-[10px] font-medium text-muted-foreground">
                {sourceLabel}
              </span>
            ) : null}
          </div>

          <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1 text-xs text-muted-foreground">
            <span className="inline-flex items-center gap-1 rounded-md bg-muted/80 px-2 py-0.5 font-medium text-foreground/80">
              {regionText}
            </span>
            {hoursPreview ? (
              <span className="inline-flex items-center gap-1">
                <Clock className="size-3 text-primary/70" aria-hidden="true" />
                <span>{hoursPreview}</span>
              </span>
            ) : null}
          </div>

          <p className="flex items-start gap-1.5 text-sm text-muted-foreground">
            <MapPin className="mt-0.5 size-3.5 shrink-0 text-primary/70" aria-hidden="true" />
            <span className="line-clamp-1 min-w-0">{addressText}</span>
          </p>
        </div>

        <div className="flex shrink-0 flex-wrap items-center gap-2 sm:flex-col sm:items-end">
          {distanceText ? (
            <Badge
              variant="outline"
              className="border-primary/30 bg-accent/80 font-semibold text-primary"
            >
              <Compass className="size-3" aria-hidden="true" />
              {distanceText}
            </Badge>
          ) : item.arcade_count > 0 ? (
            <span className="inline-flex items-center gap-1 rounded-full border border-border/80 bg-muted/60 px-2.5 py-0.5 text-xs font-medium text-foreground/85">
              <Gamepad2 className="size-3 text-primary" aria-hidden="true" />
              {totalMachines ? `${item.arcade_count} 种 · ${totalMachines} 台` : `${item.arcade_count} 个游戏种类`}
            </span>
          ) : null}

          <Badge
            variant="outline"
            className={cn(
              "font-normal",
              mapped
                ? "border-primary/25 bg-accent/55 text-primary"
                : "border-dashed text-muted-foreground"
            )}
          >
            {mapped ? <MapPin aria-hidden="true" /> : null}
            {mapped ? "地图已定位" : "暂无地图定位"}
          </Badge>
        </div>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border/70 pt-3">
        <div className="min-w-0 flex-1">
          <ArcadeTitleStrip
            titles={item.titles}
            arcadeCount={item.arcade_count}
            maxVisible={9}
            size="md"
            highlightedTitle={highlightedTitle}
          />
        </div>
        <span className="inline-flex shrink-0 items-center gap-0.5 text-xs font-medium text-muted-foreground transition-colors group-hover:text-primary">
          查看详情
          <ChevronRight className="size-3.5 transition-transform group-hover:translate-x-0.5" aria-hidden="true" />
        </span>
      </div>
    </a>
  );
}

export function ArcadeResultSkeletonList({ count = 5 }: { count?: number }) {
  return (
    <div className="grid gap-3" aria-busy="true" aria-label="正在加载机厅列表" data-testid="arcade-result-skeleton">
      {Array.from({ length: count }, (_, idx) => (
        <div
          key={idx}
          className="grid gap-3 rounded-2xl border bg-card/80 p-4 shadow-xs"
        >
          <div className="flex items-start justify-between gap-4">
            <div className="grid flex-1 gap-2">
              <div className="h-5 w-48 animate-pulse rounded-md bg-muted" />
              <div className="h-4 w-32 animate-pulse rounded-md bg-muted/80" />
              <div className="h-4 w-3/4 animate-pulse rounded-md bg-muted/70" />
            </div>
            <div className="h-6 w-20 animate-pulse rounded-full bg-muted" />
          </div>
          <div className="flex gap-2 border-t border-border/60 pt-3">
            <div className="size-8 animate-pulse rounded-lg bg-muted" />
            <div className="size-8 animate-pulse rounded-lg bg-muted" />
            <div className="size-8 animate-pulse rounded-lg bg-muted" />
            <div className="size-8 animate-pulse rounded-lg bg-muted" />
          </div>
        </div>
      ))}
    </div>
  );
}

export function ArcadeEmptyState({
  hasCustomFilters,
  onReset,
  onSelectTitle
}: {
  hasCustomFilters: boolean;
  onReset: () => void;
  onSelectTitle: (titleName: string) => void;
}) {
  return (
    <div
      data-testid="arcade-empty-state"
      className="flex flex-col items-center gap-4 rounded-2xl border border-dashed bg-card/75 px-5 py-12 text-center"
    >
      <div className="flex size-12 items-center justify-center rounded-2xl bg-accent/80 text-primary">
        <SearchX className="size-6" aria-hidden="true" />
      </div>
      <div className="grid max-w-md gap-1">
        <h3 className="text-base font-semibold text-foreground">没有找到符合条件的机厅</h3>
        <p className="text-sm text-muted-foreground">
          {hasCustomFilters
            ? "可以尝试放宽地区范围、更换关键词或切换热门游戏种类重新检索。"
            : "当前目录暂无可展示的机厅，请稍后重试。"}
        </p>
      </div>
      {hasCustomFilters ? (
        <Button type="button" variant="default" size="sm" onClick={onReset}>
          <RotateCcw className="size-3.5" aria-hidden="true" />
          清除全部筛选
        </Button>
      ) : null}
      <div className="grid gap-2 pt-2">
        <span className="text-xs text-muted-foreground">或者试试按热门游戏种类探索</span>
        <div className="flex flex-wrap justify-center gap-1.5">
          {POPULAR_ARCADE_TITLES.slice(0, 6).map((title) => (
            <button
              key={title}
              type="button"
              onClick={() => onSelectTitle(title)}
              className="inline-flex items-center gap-1.5 rounded-full border bg-card py-1 pr-2.5 pl-1.5 text-xs font-medium text-foreground transition-colors hover:border-primary/45 hover:bg-accent/60"
            >
              <ArcadeTitleIcon titleName={title} size="xs" fallbackStyle="tile" />
              <span>{title}</span>
            </button>
          ))}
        </div>
      </div>
    </div>
  );
}
