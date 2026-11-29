import { memo, useCallback, useEffect, useMemo, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";
import {
  approximateWgs84ToGcj02,
  getArcadeGcjPoint,
  normalizePointToGcj02,
  normalizeRouteToGcj02
} from "../../lib/amap/coords";
import { buildAmapMarkerUri, buildAmapNavigationUri } from "../../lib/amap/uri";
import { hasMapContent } from "../../lib/mapArtifacts";
import { shopIdOf } from "../../lib/shopId";
import type { AgentMapScene, ArcadeSummary, ChatMapArtifacts, GeoPoint, RouteSummary } from "../../types";
import { AmapMapCanvas, type AmapRuntime } from "./AmapMapCanvas";
import { AmapRouteOverlay } from "./AmapRouteOverlay";
import { AmapShopMarkers } from "./AmapShopMarkers";
import { MapActionBar, type MapAction } from "./MapActionBar";

type MapStatus = {
  state: "idle" | "loading" | "ready" | "disabled" | "error";
  message: string;
};

type AgentMapCardProps = {
  artifacts: ChatMapArtifacts;
  // "preview": only the map with its route or markers, as a static thumbnail.
  variant?: "full" | "preview";
};

function readPayloadString(payload: Record<string, unknown> | null | undefined, key: string): string | null {
  const value = payload?.[key];
  return typeof value === "string" && value.trim() ? value.trim() : null;
}

function readPayloadScene(payload: Record<string, unknown> | null | undefined): AgentMapScene | null {
  const scene = readPayloadString(payload, "scene");
  if (scene === "agent_candidates" || scene === "agent_route") {
    return scene;
  }
  return null;
}

function routeModeToUriMode(mode?: string | null): "walk" | "car" {
  const normalized = mode?.toLowerCase();
  return normalized === "driving" || normalized === "drive" || normalized === "car" ? "car" : "walk";
}

function routeModeLabel(mode?: string | null): string {
  const normalized = mode?.toLowerCase();
  if (normalized === "driving" || normalized === "drive" || normalized === "car") {
    return "驾车";
  }
  if (normalized === "walking" || normalized === "walk") {
    return "步行";
  }
  return mode || "路线";
}

function formatDistance(distance?: number | null): string {
  if (typeof distance !== "number" || !Number.isFinite(distance)) {
    return "距离待确认";
  }
  if (distance >= 1000) {
    return `${(distance / 1000).toFixed(distance >= 10_000 ? 0 : 1)} km`;
  }
  return `${Math.round(distance)} m`;
}

function formatDuration(duration?: number | null): string {
  if (typeof duration !== "number" || !Number.isFinite(duration)) {
    return "时间待确认";
  }
  const minutes = Math.max(1, Math.round(duration / 60));
  if (minutes >= 60) {
    const hours = Math.floor(minutes / 60);
    const rest = minutes % 60;
    return rest ? `${hours} 小时 ${rest} 分钟` : `${hours} 小时`;
  }
  return `${minutes} 分钟`;
}

function firstShopWithGeo(shops: ArcadeSummary[]): ArcadeSummary | null {
  return shops.find((shop) => Boolean(getArcadeGcjPoint(shop))) ?? null;
}

function findShop(shops: ArcadeSummary[], shopId?: number | null): ArcadeSummary | null {
  if (shopId == null) {
    return null;
  }
  return shops.find((shop) => shopIdOf(shop) === shopId) ?? null;
}

function defaultSelectedId(artifacts: ChatMapArtifacts): number | null {
  return shopIdOf(artifacts.destination ?? firstShopWithGeo(artifacts.shops) ?? artifacts.shops[0] ?? null);
}

function getFallbackRegionName(shop?: ArcadeSummary | null): string {
  return shop?.city_name?.trim() || shop?.province_name?.trim() || shop?.county_name?.trim() || "";
}

function routeDestinationPoint(route: RouteSummary | null, destination?: ArcadeSummary | null): GeoPoint | null {
  return getArcadeGcjPoint(destination) ?? normalizePointToGcj02(route?.destination);
}

export const AgentMapCard = memo(function AgentMapCard({ artifacts, variant = "full" }: AgentMapCardProps) {
  const [mapRuntime, setMapRuntime] = useState<AmapRuntime | null>(null);
  const [mapStatus, setMapStatus] = useState<MapStatus>({ state: "idle", message: "" });
  const [selectedShopId, setSelectedShopId] = useState<number | null>(() => defaultSelectedId(artifacts));

  const normalizedRoute = useMemo(() => normalizeRouteToGcj02(artifacts.route), [artifacts.route]);
  const scene = readPayloadScene(artifacts.view_payload) ?? (normalizedRoute ? "agent_route" : "agent_candidates");
  const isRouteScene = scene === "agent_route";
  const hasRoute = isRouteScene && Boolean(normalizedRoute);
  const isRoutePending = isRouteScene && artifacts.route_pending && !normalizedRoute;
  const destination = artifacts.destination ?? findShop(artifacts.shops, selectedShopId) ?? artifacts.shops[0] ?? null;
  const selectedShop = findShop(artifacts.shops, selectedShopId) ?? destination ?? firstShopWithGeo(artifacts.shops);
  const selectedPoint = getArcadeGcjPoint(selectedShop);
  const destinationPoint = routeDestinationPoint(normalizedRoute, destination);
  const clientOrigin = artifacts.client_location ? approximateWgs84ToGcj02(artifacts.client_location) : null;
  const routeOrigin = normalizedRoute?.origin ?? clientOrigin;
  const fallbackShop = destination ?? selectedShop;
  const title =
    readPayloadString(artifacts.view_payload, "title")
    ?? (isRoutePending
      ? "正在规划路线"
      : hasRoute
      ? `前往 ${destination?.name ?? "目标机厅"}`
      : artifacts.shops.length
        ? "候选机厅地图"
        : "地图卡片");
  const subtitle = hasRoute
    ? `${routeModeLabel(normalizedRoute?.mode)} · ${formatDistance(normalizedRoute?.distance_m)} · ${formatDuration(normalizedRoute?.duration_s)}`
    : isRoutePending
      ? "正在确认起点、终点并计算导航路径"
    : `${artifacts.shops.length} 个候选机厅，${artifacts.shops.filter((shop) => getArcadeGcjPoint(shop)).length} 个可定位`;
  const mapCenter = hasRoute
    ? destinationPoint ?? routeOrigin ?? selectedPoint
    : selectedPoint ?? getArcadeGcjPoint(firstShopWithGeo(artifacts.shops));
  const mapZoom = hasRoute ? 13 : selectedPoint ? 14 : 11;

  const destinationId = shopIdOf(artifacts.destination);
  useEffect(() => {
    const nextSelected = defaultSelectedId(artifacts);
    setSelectedShopId((current) => {
      if (current != null && artifacts.shops.some((shop) => shopIdOf(shop) === current)) {
        return current;
      }
      return nextSelected;
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps -- re-run only when the shops or destination change
  }, [destinationId, artifacts.shops]);

  const handleMapRuntimeChange = useCallback((runtime: AmapRuntime | null) => {
    setMapRuntime(runtime);
  }, []);

  const handleMapStatusChange = useCallback((state: MapStatus["state"], message?: string) => {
    setMapStatus({ state, message: message ?? "" });
  }, []);

  const actions = useMemo<MapAction[]>(() => {//定义地图操作按钮，优先展示路线相关操作，其次是候选机厅相关操作
    if (isRouteScene) {
      const target = destinationPoint;
      if (!target) {
        return [];
      }
      const destinationName = destination?.name ?? "目标机厅";
      return [
        {
          key: "route-web",
          label: "网页打开",
          href: buildAmapNavigationUri({
            destination: target,
            destinationName,
            origin: routeOrigin,
            originName: artifacts.client_location?.region_text || artifacts.client_location?.formatted_address || "我的位置",
            mode: routeModeToUriMode(normalizedRoute?.mode),
            callnative: false
          }),
          emphasis: "secondary"
        },
        {
          key: "route-app",
          label: "打开高德 App",
          href: buildAmapNavigationUri({
            destination: target,
            destinationName,
            origin: routeOrigin,
            originName: artifacts.client_location?.region_text || artifacts.client_location?.formatted_address || "我的位置",
            mode: routeModeToUriMode(normalizedRoute?.mode),
            callnative: true
          }),
          emphasis: "primary"
        }
      ];
    }

    if (!selectedShop || !selectedPoint) {
      return [];
    }
    return [
      {
        key: "candidate-web",
        label: "网页打开",
        href: buildAmapMarkerUri({ point: selectedPoint, name: selectedShop.name, callnative: false }),
        emphasis: "secondary"
      },
      {
        key: "candidate-app",
        label: "打开高德 App",
        href: buildAmapMarkerUri({ point: selectedPoint, name: selectedShop.name, callnative: true }),
        emphasis: "primary"
      }
    ];
  }, [
    artifacts.client_location?.formatted_address,
    artifacts.client_location?.region_text,
    destination?.name,
    destinationPoint,
    isRouteScene,
    normalizedRoute?.mode,
    routeOrigin,
    selectedPoint,
    selectedShop
  ]);

  const mapStatusText = useMemo(() => {
    if (mapStatus.state === "disabled") {
      return mapStatus.message || "未配置高德地图 Web JS Key；已保留候选列表和高德跳转。";
    }
    if (mapStatus.state === "error") {
      return mapStatus.message || "地图加载失败；已保留候选列表和高德跳转。";
    }
    if (mapStatus.state === "loading") {
      return "地图加载中...";
    }
    if (isRoutePending) {
      return "路线规划中...";
    }
    if (hasRoute && artifacts.route_pending) {
      return "路线事件已到达，正在等待最终回复补全文本。";
    }
    if (hasRoute && !destinationPoint) {
      return "路线已生成，但终点坐标暂不可用。";
    }
    if (!hasRoute && !artifacts.shops.some((shop) => getArcadeGcjPoint(shop))) {
      return "候选机厅暂时没有可地图定位的坐标。";
    }
    return "";
  }, [artifacts.route_pending, artifacts.shops, destinationPoint, hasRoute, isRoutePending, mapStatus]);

  if (!hasMapContent(artifacts)) {
    return null;
  }

  if (variant === "preview") {
    return (
      <div className="relative" data-testid="map-preview">
        <AmapMapCanvas
          center={mapCenter}
          zoom={mapZoom}
          fallbackRegionName={getFallbackRegionName(fallbackShop)}
          emptyMessage={hasRoute ? "路线地图" : "候选机厅地图"}
          onRuntimeChange={handleMapRuntimeChange}
          onStatusChange={handleMapStatusChange}
          interactive={false}
          className="min-h-0 h-40 rounded-none border-0 sm:h-48"
        />
        {hasRoute ? (
          <AmapRouteOverlay runtime={mapRuntime} route={normalizedRoute} />
        ) : !isRouteScene ? (
          <AmapShopMarkers
            runtime={mapRuntime}
            shops={artifacts.shops}
            selectedShopId={selectedShopId}
            onSelectShop={() => undefined}
          />
        ) : null}
      </div>
    );
  }

  return (
    <section className="grid gap-3" data-testid={isRouteScene ? "agent-route-card" : "agent-candidates-card"}>
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="text-xs tracking-wider text-muted-foreground">{isRouteScene ? "路线卡片" : "候选地图"}</p>
          <h3 className="mt-0.5 text-base font-semibold">{title}</h3>
          <span className="text-sm text-muted-foreground">{subtitle}</span>
        </div>
        {artifacts.route_pending ? (
          <Badge variant="outline" className="shrink-0 border-highlight/40 bg-highlight-soft text-highlight-foreground">
            渐进展示
          </Badge>
        ) : null}
      </div>

      <div className="relative min-w-0">
        {isRoutePending ? (
          <div className="amap-canvas-shell" data-testid="agent-route-pending">
            <div className="amap-empty-copy">正在计算导航路线...</div>
          </div>
        ) : (
          <AmapMapCanvas
            center={mapCenter}
            zoom={mapZoom}
            fallbackRegionName={getFallbackRegionName(fallbackShop)}
            emptyMessage={hasRoute ? "路线地图" : "候选机厅地图"}
            onRuntimeChange={handleMapRuntimeChange}
            onStatusChange={handleMapStatusChange}
          />
        )}
        {hasRoute ? (
          <AmapRouteOverlay runtime={mapRuntime} route={normalizedRoute} />
        ) : !isRouteScene ? (
          <AmapShopMarkers
            runtime={mapRuntime}
            shops={artifacts.shops}
            selectedShopId={selectedShopId}
            onSelectShop={(shop) => setSelectedShopId(shopIdOf(shop))}
          />
        ) : null}
        {mapStatusText ? (
          <p className="mt-2 rounded-md bg-highlight-soft px-3 py-2 text-sm text-highlight-foreground">{mapStatusText}</p>
        ) : null}
      </div>

      {isRouteScene ? (
        <div className="grid gap-2 rounded-lg border bg-card p-3">
          <strong className="font-medium">{isRoutePending ? "正在准备导航" : destination?.name ?? "目标机厅"}</strong>
          <p className="text-sm text-muted-foreground">
            {isRoutePending ? "路线结果生成后会自动更新此卡片。" : destination?.address ?? "终点地址待补充"}
          </p>
          {hasRoute ? (
            <div className="flex flex-wrap gap-2">
              <Badge variant="secondary" className="bg-accent text-primary">{formatDistance(normalizedRoute?.distance_m)}</Badge>
              <Badge variant="secondary" className="bg-accent text-primary">{formatDuration(normalizedRoute?.duration_s)}</Badge>
              <Badge variant="secondary" className="bg-accent text-primary">{normalizedRoute?.provider ?? "provider 待确认"}</Badge>
            </div>
          ) : null}
          {normalizedRoute?.hint ? <small className="text-xs text-muted-foreground">{normalizedRoute.hint}</small> : null}
        </div>
      ) : (
        <ul className="grid gap-2">
          {artifacts.shops.slice(0, 6).map((shop) => {
            const mapped = Boolean(getArcadeGcjPoint(shop));
            const shopId = shopIdOf(shop);
            const active = shopId !== null && shopId === selectedShopId;
            return (
              <li key={shopId ?? shop.name}>
                <button
                  type="button"
                  aria-pressed={active}
                  onClick={() => setSelectedShopId(shopId)}
                  data-testid={`agent-candidate-${shopId}`}
                  className={cn(
                    "grid w-full gap-0.5 rounded-lg border bg-card px-3 py-2 text-left transition hover:border-primary/40",
                    active && "border-primary/60 ring-2 ring-primary/15"
                  )}
                >
                  <b className="font-medium">{shop.name}</b>
                  <span className="text-sm text-muted-foreground">{shop.address || "暂无地址"}</span>
                  <small className="text-xs text-muted-foreground">{mapped ? "地图已定位" : "暂无地图定位"}</small>
                </button>
              </li>
            );
          })}
        </ul>
      )}
      <MapActionBar actions={actions} />
    </section>
  );
});
