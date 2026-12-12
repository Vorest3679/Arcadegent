import { useLayoutEffect, useRef, useState } from "react";
import { Check, Copy, Navigation, RotateCcw } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { ArcadeDetailHero } from "./ArcadeDetailHero";
import { ArcadeDetailMapCard } from "./ArcadeDetailMapCard";
import { ArcadeMachineListCard } from "./ArcadeMachineListCard";
import { ArcadeShareCardDialog } from "./ArcadeShareCardDialog";
import { ArcadeVisitInfoSection } from "./ArcadeVisitInfoSection";
import { useArcadeDetailController } from "./useArcadeDetailController";

function DetailLoadingSkeleton() {
  return (
    <div className="grid gap-5" aria-busy="true" aria-label="正在加载机厅详情">
      <Card className="gap-4 p-5 sm:p-6">
        <div className="h-7 w-64 animate-pulse rounded-lg bg-muted" />
        <div className="flex gap-2">
          <div className="h-6 w-28 animate-pulse rounded-full bg-muted" />
          <div className="h-6 w-24 animate-pulse rounded-full bg-muted" />
        </div>
        <div className="flex gap-2 pt-1">
          <div className="size-8 animate-pulse rounded-lg bg-muted" />
          <div className="size-8 animate-pulse rounded-lg bg-muted" />
          <div className="size-8 animate-pulse rounded-lg bg-muted" />
        </div>
      </Card>
      <div className="grid gap-5 lg:grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)] lg:items-start">
        <Card className="gap-3 p-5 lg:col-start-2 lg:row-start-1">
          <div className="h-5 w-24 animate-pulse rounded bg-muted" />
          <div className="h-72 animate-pulse rounded-xl bg-muted/70" />
        </Card>
        <Card className="gap-3 p-5 lg:col-start-1 lg:row-start-1">
          <div className="h-5 w-32 animate-pulse rounded bg-muted" />
          <div className="grid gap-2.5 sm:grid-cols-2">
            <div className="h-24 animate-pulse rounded-xl bg-muted/70" />
            <div className="h-24 animate-pulse rounded-xl bg-muted/70" />
          </div>
        </Card>
      </div>
    </div>
  );
}

type ArcadeDetailPageProps = {
  shopId: number | null;
  rawShopId: string;
};

export function ArcadeDetailPage({ shopId, rawShopId }: ArcadeDetailPageProps) {
  const ctrl = useArcadeDetailController(shopId);
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const contentRef = useRef<HTMLDivElement | null>(null);
  const [mapMaxHeight, setMapMaxHeight] = useState<number | null>(null);
  const [shareCardOpen, setShareCardOpen] = useState(false);

  // Size the map card so its bottom stays inside the first viewport on both
  // desktop and mobile, instead of always using a fixed canvas height.
  useLayoutEffect(() => {
    const scroller = scrollRef.current;
    const content = contentRef.current;
    if (!scroller || !content || !ctrl.selectedArcade) {
      setMapMaxHeight(null);
      return;
    }

    const heroEl = content.querySelector<HTMLElement>('[data-testid="arcade-detail-hero"]');
    const update = () => {
      const contentStyle = getComputedStyle(content);
      const paddingTop = Number.parseFloat(contentStyle.paddingTop) || 0;
      const gap = Number.parseFloat(contentStyle.rowGap) || 0;
      const heroHeight = heroEl?.offsetHeight ?? 0;
      const mobileBar = document.querySelector<HTMLElement>('[data-testid="arcade-detail-mobile-bar"]');
      const bottomInset = (mobileBar?.offsetHeight ?? 0) + 8;
      const mapTop = scroller.getBoundingClientRect().top + paddingTop + heroHeight + gap;
      setMapMaxHeight(Math.max(0, Math.round(window.innerHeight - mapTop - bottomInset)));
    };

    update();
    window.addEventListener("resize", update);
    const observer = new ResizeObserver(update);
    if (heroEl) {
      observer.observe(heroEl);
    }
    observer.observe(content);
    return () => {
      window.removeEventListener("resize", update);
      observer.disconnect();
    };
  }, [ctrl.selectedArcade]);

  return (
    <div ref={scrollRef} className="min-h-0 flex-1 overflow-y-auto">
      <div ref={contentRef} className="mx-auto flex w-full max-w-6xl flex-col gap-5 p-4 pb-8 sm:p-6">
        {shopId === null ? (
          <Card className="items-start gap-3 p-6" data-testid="arcade-detail-error">
            <h2 className="text-base font-semibold">无效的机厅编号</h2>
            <p className="text-sm text-muted-foreground">无法解析路径中的机厅编号“{rawShopId}”，请从机厅列表重新选择。</p>
            <Button asChild size="sm">
              <a href="/arcades" onClick={ctrl.handleBackToList}>返回机厅查找</a>
            </Button>
          </Card>
        ) : null}

        {shopId !== null && ctrl.detailLoading && !ctrl.selectedArcade ? <DetailLoadingSkeleton /> : null}

        {shopId !== null && ctrl.detailError && !ctrl.selectedArcade ? (
          <Card className="items-start gap-3 p-6" data-testid="arcade-detail-error">
            <h2 className="text-base font-semibold">加载机厅详情失败</h2>
            <p className="text-sm text-destructive">{ctrl.detailError}</p>
            <div className="flex flex-wrap gap-2">
              <Button type="button" variant="outline" size="sm" className="bg-card" onClick={() => void ctrl.loadDetail(shopId)}>
                <RotateCcw aria-hidden="true" />
                重试
              </Button>
              <Button asChild size="sm">
                <a href="/arcades" onClick={ctrl.handleBackToList}>返回机厅查找</a>
              </Button>
            </div>
          </Card>
        ) : null}

        {ctrl.selectedArcade ? (
          <>
            <ArcadeDetailHero
              shopId={shopId}
              arcade={ctrl.selectedArcade}
              detail={ctrl.selectedDetail}
              mapped={ctrl.mapped}
              regionLabel={ctrl.selectedRegionLabel}
              updatedDate={ctrl.updatedDate}
              totalMachines={ctrl.totalMachines}
              priceText={ctrl.priceText}
              openingHours={ctrl.openingHours}
              overviewTitles={ctrl.overviewTitles}
              primaryNavAction={ctrl.primaryNavAction}
              detailError={ctrl.detailError}
              onAskAgentRoute={ctrl.handleAskAgentRoute}
              onShareCard={() => setShareCardOpen(true)}
              onRetryDetail={(id) => void ctrl.loadDetail(id)}
            />

            <div className="grid gap-5 lg:grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)] lg:items-start">
              {/* Mobile keeps text and map close together: the map follows the hero,
                  while desktop keeps it in the right column. */}
              <div className="lg:col-start-2 lg:row-start-1 lg:sticky lg:top-5">
                <ArcadeDetailMapCard
                  shopId={shopId}
                  arcade={ctrl.selectedArcade}
                  engine={ctrl.selectedEngine}
                  center={ctrl.mapCenter}
                  zoom={ctrl.mapZoom}
                  point={ctrl.selectedPoint}
                  regionLabel={ctrl.selectedRegionLabel}
                  fallbackRegionName={ctrl.selectedFallbackRegionName}
                  mapStatusText={ctrl.mapStatusText}
                  positionHint={ctrl.positionHint}
                  actions={ctrl.actions}
                  externalUrl={ctrl.externalUrl}
                  maxHeight={mapMaxHeight}
                  onStatusChange={ctrl.handleMapStatusChange}
                  onAmapRuntimeChange={ctrl.setMapRuntime}
                />
              </div>

              <div className="grid gap-5 lg:col-start-1 lg:row-start-1">
                <ArcadeMachineListCard
                  shopId={shopId}
                  detail={ctrl.selectedDetail}
                  totalMachines={ctrl.totalMachines}
                />
                <ArcadeVisitInfoSection
                  arcade={ctrl.selectedArcade}
                  detail={ctrl.selectedDetail}
                  mapped={ctrl.mapped}
                  openingHours={ctrl.openingHours}
                  commentMarkup={ctrl.commentMarkup}
                />
              </div>
            </div>

            <ArcadeShareCardDialog
              open={shareCardOpen}
              onOpenChange={setShareCardOpen}
              shopId={shopId}
              name={ctrl.selectedArcade.name}
              regionLabel={ctrl.selectedRegionLabel}
              address={ctrl.selectedArcade.address ?? null}
              kindCount={ctrl.overviewTitles.length > 0
                ? ctrl.overviewTitles.length
                : ctrl.selectedDetail
                  ? ctrl.selectedDetail.arcades.length
                  : ctrl.selectedArcade.arcade_count}
              totalMachines={ctrl.totalMachines}
              priceText={ctrl.priceText}
              openingHours={ctrl.openingHours}
              titles={ctrl.overviewTitles}
              mapped={ctrl.mapped}
              updatedDate={ctrl.updatedDate}
            />
          </>
        ) : null}
      </div>

      {ctrl.selectedArcade ? (
        <div
          data-testid="arcade-detail-mobile-bar"
          className="sticky bottom-0 z-20 flex items-center justify-between gap-3 border-t bg-card/95 px-4 py-3 shadow-lg backdrop-blur-md pb-[calc(0.75rem+var(--safe-bottom))] lg:hidden"
        >
          <div className="min-w-0">
            <p className="truncate text-sm font-semibold text-foreground">{ctrl.selectedArcade.name}</p>
            <p className="truncate text-xs text-muted-foreground">
              {ctrl.selectedDetail
                ? `${ctrl.selectedDetail.arcades.length} 个游戏种类`
                : `${ctrl.selectedArcade.arcade_count} 个游戏种类`}
              {ctrl.totalMachines ? ` · 共 ${ctrl.totalMachines} 台` : ""}
            </p>
          </div>
          {ctrl.primaryNavAction ? (
            <Button asChild size="sm" className="shrink-0 rounded-xl">
              <a href={ctrl.primaryNavAction.href} target="_blank" rel="noreferrer">
                <Navigation aria-hidden="true" />
                {ctrl.primaryNavAction.label}
              </a>
            </Button>
          ) : ctrl.selectedArcade.address ? (
            <Button
              type="button"
              size="sm"
              variant="outline"
              className="shrink-0 rounded-xl bg-card"
              onClick={() => void ctrl.handleCopy("address", ctrl.selectedArcade?.address ?? "")}
            >
              {ctrl.copiedField === "address" ? (
                <Check className="size-3.5 text-primary" aria-hidden="true" />
              ) : (
                <Copy className="size-3.5" aria-hidden="true" />
              )}
              {ctrl.copiedField === "address" ? "已复制" : "复制地址"}
            </Button>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
