import { useCallback, useMemo, useState } from "react";
import { useAmapRouteOverlay } from "../../hooks/map/useAmapRouteOverlay";
import { useAmapShopMarkers } from "../../hooks/map/useAmapShopMarkers";
import { useMapLibreRouteOverlay } from "../../hooks/map/useMapLibreRouteOverlay";
import { useMapLibreShopMarkers } from "../../hooks/map/useMapLibreShopMarkers";
import type { AmapRuntime, MapLibreRuntime } from "../../lib/map/runtime";
import type { ArcadeSummary, GeoPoint, MapEngine, RouteSummary } from "../../types";
import { normalizePointForEngine } from "../../lib/map/coords";
import { AmapMapCanvas } from "./AmapMapCanvas";
import { MapLibreCanvas, type MapLibreStatus } from "./MapLibreCanvas";

export type UnifiedMapStatus = MapLibreStatus;

type UnifiedMapViewProps = {
  engine: MapEngine;
  center?: GeoPoint | null;
  zoom?: number;
  fallbackRegionName?: string | null;
  emptyMessage?: string;
  interactive?: boolean;
  className?: string;
  shops?: ArcadeSummary[];
  shop?: ArcadeSummary | null;
  point?: GeoPoint | null;
  route?: RouteSummary | null;
  selectedShopId?: number | null;
  onSelectShop?: (shop: ArcadeSummary) => void;
  onStatusChange?: (status: UnifiedMapStatus, message?: string) => void;
  onAmapRuntimeChange?: (runtime: AmapRuntime | null) => void;
};

export function UnifiedMapView({
  engine,
  center,
  zoom = 12,
  fallbackRegionName,
  emptyMessage,
  interactive = true,
  className,
  shops,
  shop,
  point,
  route,
  selectedShopId,
  onSelectShop,
  onStatusChange,
  onAmapRuntimeChange
}: UnifiedMapViewProps) {
  const [amapRuntime, setAmapRuntime] = useState<AmapRuntime | null>(null);
  const [maplibreRuntime, setMaplibreRuntime] = useState<MapLibreRuntime | null>(null);

  const handleAmapRuntime = useCallback(
    (runtime: AmapRuntime | null) => {
      setAmapRuntime(runtime);
      onAmapRuntimeChange?.(runtime);
    },
    [onAmapRuntimeChange]
  );
  const handleMaplibreRuntime = useCallback((runtime: MapLibreRuntime | null) => {
    setMaplibreRuntime(runtime);
  }, []);
  const handleStatus = useCallback(
    (status: UnifiedMapStatus, message?: string) => {
      onStatusChange?.(status, message);
    },
    [onStatusChange]
  );

  const centerForEngine = useMemo(
    () => normalizePointForEngine(center, engine),
    // eslint-disable-next-line react-hooks/exhaustive-deps -- stabilize reference by coordinate value
    [center?.lng, center?.lat, center?.coord_system, center?.source, center?.precision, engine]
  );
  const pointForEngine = useMemo(
    () => normalizePointForEngine(point, engine),
    // eslint-disable-next-line react-hooks/exhaustive-deps -- stabilize reference by coordinate value
    [point?.lng, point?.lat, point?.coord_system, point?.source, point?.precision, engine]
  );

  useMapLibreShopMarkers({
    runtime: maplibreRuntime,
    engine,
    shops,
    shop,
    point: pointForEngine,
    selectedShopId,
    onSelectShop,
    enabled: engine === "maplibre" && !route
  });
  useMapLibreRouteOverlay({
    runtime: maplibreRuntime,
    route,
    enabled: engine === "maplibre" && Boolean(route)
  });
  useAmapShopMarkers({
    runtime: amapRuntime,
    shops,
    shop,
    point: pointForEngine,
    selectedShopId,
    onSelectShop,
    enabled: engine === "amap" && !route
  });
  useAmapRouteOverlay({
    runtime: amapRuntime,
    route,
    enabled: engine === "amap" && Boolean(route)
  });

  if (engine === "maplibre") {
    return (
      <MapLibreCanvas
        center={centerForEngine}
        zoom={zoom}
        fallbackRegionName={fallbackRegionName}
        emptyMessage={emptyMessage}
        interactive={interactive}
        className={className}
        onRuntimeChange={handleMaplibreRuntime}
        onStatusChange={handleStatus}
      />
    );
  }

  return (
    <AmapMapCanvas
      center={centerForEngine}
      zoom={zoom}
      fallbackRegionName={fallbackRegionName}
      emptyMessage={emptyMessage}
      interactive={interactive}
      className={className}
      onRuntimeChange={handleAmapRuntime}
      onStatusChange={handleStatus}
    />
  );
}
