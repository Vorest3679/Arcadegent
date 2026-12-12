import {
  CalendarClock,
  Clock,
  Coins,
  Gamepad2,
  ImageDown,
  MapPin,
  MessageSquareText,
  Navigation
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { cn } from "@/lib/utils";
import type { ArcadeDetail, ArcadeSummary, ArcadeTitleSummary } from "@/types";
import type { MapAction } from "../map/MapActionBar";
import { ArcadeTitleStrip } from "../arcade/ArcadeTitleIcon";

type ArcadeDetailHeroProps = {
  shopId: number | null;
  arcade: ArcadeSummary;
  detail: ArcadeDetail | null;
  mapped: boolean;
  regionLabel: string;
  updatedDate: string | null;
  totalMachines: number | null;
  priceText: string | null;
  openingHours: string[];
  overviewTitles: ArcadeTitleSummary[];
  primaryNavAction: MapAction | null;
  detailError: string;
  onAskAgentRoute: () => void;
  onShareCard: () => void;
  onRetryDetail: (shopId: number) => void;
};

export function ArcadeDetailHero({
  shopId,
  arcade,
  detail,
  mapped,
  regionLabel,
  updatedDate,
  totalMachines,
  priceText,
  openingHours,
  overviewTitles,
  primaryNavAction,
  detailError,
  onAskAgentRoute,
  onShareCard,
  onRetryDetail
}: ArcadeDetailHeroProps) {
  return (
    <Card
      className="overflow-hidden rounded-2xl border bg-card/95 p-0 shadow-sm"
      data-testid="arcade-detail-hero"
    >
      <div className="grid gap-4 bg-gradient-to-br from-accent/45 via-card to-card p-5 sm:p-6">
        <div className="flex flex-col gap-4 lg:flex-row lg:items-start lg:justify-between">
          <div className="min-w-0 flex-1 grid gap-2.5">
            <div className="flex flex-wrap items-center gap-2">
              <Badge
                variant="outline"
                className={cn(
                  "font-normal",
                  mapped
                    ? "border-primary/30 bg-accent/80 text-primary"
                    : "border-dashed bg-card text-muted-foreground"
                )}
              >
                {mapped ? <MapPin aria-hidden="true" /> : null}
                {mapped ? "地图已定位" : "暂无地图定位"}
              </Badge>
              {regionLabel ? (
                <span className="text-xs font-medium text-muted-foreground">{regionLabel}</span>
              ) : null}
              {updatedDate ? (
                <span className="inline-flex items-center gap-1 text-xs text-muted-foreground">
                  <CalendarClock className="size-3" aria-hidden="true" />
                  更新于 {updatedDate}
                </span>
              ) : null}
            </div>

            <h2
              className="text-2xl font-bold tracking-tight text-foreground sm:text-3xl"
              data-testid="browser-detail-title"
            >
              {arcade.name}
            </h2>

            <div className="flex flex-wrap items-center gap-2 pt-0.5 text-xs">
              {/* Mobile repeats this summary in the sticky bottom bar, so keep the hero compact. */}
              <span
                className="hidden items-center gap-1.5 rounded-xl border bg-card/90 px-3 py-1.5 font-medium text-foreground lg:inline-flex"
                data-testid="arcade-detail-hero-count"
              >
                <Gamepad2 className="size-3.5 text-primary" aria-hidden="true" />
                <span>{detail ? detail.arcades.length : arcade.arcade_count} 个游戏种类</span>
                {totalMachines ? (
                  <span className="text-muted-foreground">· 共 {totalMachines} 台</span>
                ) : null}
              </span>

              {priceText ? (
                <span className="inline-flex items-center gap-1.5 rounded-xl border bg-card/90 px-3 py-1.5 font-medium text-foreground">
                  <Coins className="size-3.5 text-highlight-foreground" aria-hidden="true" />
                  <span>参考币价：{priceText}</span>
                </span>
              ) : null}

              {openingHours.length > 0 ? (
                <span className="inline-flex items-center gap-1.5 rounded-xl border bg-card/90 px-3 py-1.5 font-medium text-foreground">
                  <Clock className="size-3.5 text-primary" aria-hidden="true" />
                  <span className="truncate">{openingHours[0]}</span>
                </span>
              ) : null}
            </div>
          </div>

          <div className="flex shrink-0 flex-wrap items-center gap-2">
            {primaryNavAction ? (
              <Button asChild className="rounded-xl">
                <a href={primaryNavAction.href} target="_blank" rel="noreferrer">
                  <Navigation aria-hidden="true" />
                  {primaryNavAction.label}
                </a>
              </Button>
            ) : null}
            <Button
              type="button"
              variant="outline"
              className="rounded-xl bg-card"
              onClick={onAskAgentRoute}
              data-testid="arcade-detail-ask-agent"
            >
              <MessageSquareText className="size-4 text-primary" aria-hidden="true" />
              <span>问 AI 路线</span>
            </Button>
            <Button
              type="button"
              variant="outline"
              size="icon"
              className="rounded-xl bg-card lg:h-9 lg:w-auto lg:px-4"
              onClick={onShareCard}
              aria-label="分享机厅卡片"
              data-testid="arcade-detail-share-card"
            >
              <ImageDown className="size-4 text-primary" aria-hidden="true" />
              <span className="hidden lg:inline">分享卡片</span>
            </Button>
          </div>
        </div>

        {overviewTitles.length > 0 ? (
          <div className="min-w-0 border-t border-border/70 pt-3.5">
            <ArcadeTitleStrip
              titles={overviewTitles}
              arcadeCount={arcade.arcade_count}
              maxVisible={14}
              size="sm"
            />
          </div>
        ) : null}

        {detailError && shopId !== null ? (
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-destructive/25 bg-destructive/10 px-3.5 py-2.5 text-sm text-destructive">
            <span>{detailError}</span>
            <Button
              type="button"
              variant="outline"
              size="xs"
              className="bg-card text-foreground"
              onClick={() => onRetryDetail(shopId)}
            >
              重试
            </Button>
          </div>
        ) : null}
      </div>
    </Card>
  );
}
