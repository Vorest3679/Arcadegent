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
  onStatusChange,
  onAmapRuntimeChange
}: ArcadeDetailMapCardProps) {
  return (
    <Card className="gap-3.5 rounded-2xl p-4 sm:p-5 lg:sticky lg:top-5">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h3 className="text-base font-semibold">位置地图</h3>
        {regionLabel ? (
          <span className="text-xs text-muted-foreground">{regionLabel}</span>
        ) : null}
      </div>

      <div className="relative">
        <UnifiedMapView
          engine={engine}
          center={center}
          zoom={zoom}
          fallbackRegionName={fallbackRegionName}
          emptyMessage="等待地图就绪"
          className="min-h-[300px] sm:min-h-[360px] lg:min-h-[400px]"
          onStatusChange={onStatusChange}
          onAmapRuntimeChange={onAmapRuntimeChange}
          shop={arcade}
          point={point}
          selectedShopId={shopId}
        />
        {mapStatusText ? (
          <p className="mt-2.5 rounded-xl bg-highlight-soft px-3 py-2 text-xs leading-relaxed text-highlight-foreground">
            {mapStatusText}
          </p>
        ) : null}
      </div>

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
  );
}
