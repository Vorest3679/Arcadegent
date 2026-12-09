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
  }, [maxHeight, mapStatusText, positionHint, actions, externalUrl, engine]);

  return (
    <div ref={wrapperRef}>
      <Card className="gap-2.5 rounded-2xl p-3.5 sm:p-4" data-testid="arcade-detail-map-card">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h3 className="text-sm font-semibold">位置地图</h3>
          <div className="flex items-center gap-2">
            {externalUrl ? (
              <a
                href={externalUrl}
                target="_blank"
                rel="noopener noreferrer"
                title="查看原始页面"
                aria-label="查看原始页面"
                className="inline-flex items-center text-primary transition-colors hover:text-primary/80"
              >
                <ExternalLink className="size-3.5" aria-hidden="true" />
              </a>
            ) : null}
            {regionLabel ? (
              <span className="text-xs text-muted-foreground">{regionLabel}</span>
            ) : null}
          </div>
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
        <MapActionBar actions={actions} compact />
      </Card>
    </div>
  );
}
