import { useLayoutEffect, useRef, useState } from "react";
import { ExternalLink } from "lucide-react";
import { Card } from "@/components/ui/card";
import type { AmapRuntime } from "@/lib/map/runtime";
import type { ArcadeSummary, GeoPoint, MapEngine } from "@/types";
import { MapActionBar, type MapAction } from "../map/MapActionBar";
import { UnifiedMapView, type UnifiedMapStatus } from "../map/UnifiedMapView";

type ArcadeDetailMapCardProps = {
  shopId: number | null;
  arcade: ArcadeSummary;
  engine: MapEngine;
  center: GeoPoint | null;
  zoom: number;
  point: GeoPoint | null;
  regionLabel: string;
  fallbackRegionName: string;
  mapStatusText: string;
  positionHint: string | null;
  actions: MapAction[];
  updatedDate: string | null;
  externalUrl: string | null;
  maxHeight?: number | null;
  onStatusChange: (state: UnifiedMapStatus, message?: string) => void;
  onAmapRuntimeChange: (runtime: AmapRuntime | null) => void;
};

export function ArcadeDetailMapCard({
  shopId,
  arcade,
  engine,
  center,
  zoom,
  point,
  regionLabel,
  fallbackRegionName,
  mapStatusText,
  positionHint,
  actions,
  updatedDate,
  externalUrl,
  maxHeight,
  onStatusChange,
  onAmapRuntimeChange
}: ArcadeDetailMapCardProps) {
  const wrapperRef = useRef<HTMLDivElement | null>(null);
  const viewportRef = useRef<HTMLDivElement | null>(null);
  const [canvasHeight, setCanvasHeight] = useState<number | null>(null);

  useLayoutEffect(() => {
    const wrapper = wrapperRef.current;
    const viewport = viewportRef.current;
    if (!wrapper || !viewport) {
      return;
    }
    if (!maxHeight || maxHeight <= 0) {
      setCanvasHeight(null);
      return;
    }
    const naturalHeight = window.matchMedia("(min-width: 1024px)").matches
      ? 400
      : window.matchMedia("(min-width: 640px)").matches
        ? 360
        : 300;
    const chromeHeight = wrapper.offsetHeight - viewport.offsetHeight;
    const target = Math.max(120, Math.min(naturalHeight, maxHeight - chromeHeight));
    setCanvasHeight(Math.round(target));
  }, [maxHeight, mapStatusText, positionHint, actions, updatedDate, externalUrl, engine]);

  return (
    <div ref={wrapperRef}>
      <Card className="gap-3.5 rounded-2xl p-4 sm:p-5" data-testid="arcade-detail-map-card">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h3 className="text-base font-semibold">位置地图</h3>
          {regionLabel ? (
            <span className="text-xs text-muted-foreground">{regionLabel}</span>
          ) : null}
        </div>

        <div
          className="relative"
          ref={viewportRef}
          style={canvasHeight ? { height: `${canvasHeight}px` } : undefined}
        >
          <UnifiedMapView
            engine={engine}
            center={center}
            zoom={zoom}
            fallbackRegionName={fallbackRegionName}
            emptyMessage="等待地图就绪"
            className={canvasHeight ? "h-full min-h-0" : "min-h-[300px] sm:min-h-[360px] lg:min-h-[400px]"}
            onStatusChange={onStatusChange}
            onAmapRuntimeChange={onAmapRuntimeChange}
            shop={arcade}
            point={point}
            selectedShopId={shopId}
          />
        </div>

        {mapStatusText ? (
          <p className="rounded-xl bg-highlight-soft px-3 py-2 text-xs leading-relaxed text-highlight-foreground">
            {mapStatusText}
          </p>
        ) : null}

        {positionHint ? <p className="text-xs text-muted-foreground">{positionHint}</p> : null}
        <MapActionBar actions={actions} />

        {externalUrl || updatedDate ? (
          <div className="flex flex-wrap items-center justify-between gap-2 border-t pt-3 text-xs text-muted-foreground">
            <span>{updatedDate ? `数据更新：${updatedDate}` : ""}</span>
            {externalUrl ? (
              <a
                href={externalUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1 font-medium text-primary hover:underline"
              >
                <span>查看原始页面</span>
                <ExternalLink className="size-3" aria-hidden="true" />
              </a>
            ) : null}
          </div>
        ) : null}
      </Card>
    </div>
  );
}
