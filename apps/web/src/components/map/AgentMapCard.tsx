import { memo, useCallback, useEffect, useMemo, useState } from "react";
import { ChevronRight } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";
import {
  getArcadeAnyPoint,
  getArcadePointForEngine,
  normalizePointForEngine,
  normalizeRouteForEngine
} from "../../lib/map/coords";
import { mapEngineForArtifacts } from "../../lib/map/engine";
import {
  buildAppleMapsMarkerUri,
  buildAppleMapsNavigationUri,
  buildGoogleMapsMarkerUri,
  buildGoogleMapsNavigationUri
} from "../../lib/map/uri";
import { buildAmapMarkerUri, buildAmapNavigationUri } from "../../lib/amap/uri";
import { hasMapContent } from "../../lib/mapArtifacts";
import { shopIdOf } from "../../lib/shopId";
import { arcadeDetailPath, isPlainLeftClick } from "../../lib/viewMode";
import type {
  AgentMapScene,
  ArcadeSummary,
  ChatMapArtifacts,
  GeoPoint,
  MapEngine,
  RouteSummary
} from "../../types";
import { MapActionBar, type MapAction } from "./MapActionBar";
import { UnifiedMapView, type UnifiedMapStatus } from "./UnifiedMapView";

type MapStatus = {
  state: UnifiedMapStatus;
  message: string;
};

type AgentMapCardProps = {
  artifacts: ChatMapArtifacts;
  // "preview": only the map with its route or markers, as a static thumbnail.
  variant?: "full" | "preview";
  onOpenShopDetail?: (shop: ArcadeSummary) => void;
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

function firstShopOnMap(shops: ArcadeSummary[], engine: MapEngine): ArcadeSummary | null {
  return shops.find((shop) => Boolean(getArcadePointForEngine(shop, engine))) ?? null;
}

function findShop(shops: ArcadeSummary[], shopId?: number | null): ArcadeSummary | null {
  if (shopId == null) {
    return null;
  }
  return shops.find((shop) => shopIdOf(shop) === shopId) ?? null;
}

function defaultSelectedId(artifacts: ChatMapArtifacts, engine: MapEngine): number | null {
  return shopIdOf(
    artifacts.destination ?? firstShopOnMap(artifacts.shops, engine) ?? artifacts.shops[0] ?? null
  );
}

function getFallbackRegionName(shop?: ArcadeSummary | null): string {
  return shop?.city_name?.trim() || shop?.province_name?.trim() || shop?.county_name?.trim() || "";
}

function clientPoint(artifacts: ChatMapArtifacts): GeoPoint | null {
  const location = artifacts.client_location;
  if (!location) {
    return null;
  }
  return {
    lng: location.lng,
    lat: location.lat,
    coord_system: "wgs84",
    source: "client",
    precision: "approx"
  };
}

function routeDestinationPoint(
  route: RouteSummary | null,
  destination: ArcadeSummary | null | undefined,
  engine: MapEngine
): GeoPoint | null {
  return getArcadePointForEngine(destination, engine) ?? normalizePointForEngine(route?.destination, engine);
}

export const AgentMapCard = memo(function AgentMapCard({
  artifacts,
  variant = "full",
  onOpenShopDetail
}: AgentMapCardProps) {
  const engine = useMemo(() => mapEngineForArtifacts(artifacts), [artifacts]);
  const [mapStatus, setMapStatus] = useState<MapStatus>({ state: "idle", message: "" });
  const [selectedShopId, setSelectedShopId] = useState<number | null>(() => defaultSelectedId(artifacts, engine));

  const normalizedRoute = useMemo(() => normalizeRouteForEngine(artifacts.route, engine), [artifacts.route, engine]);
  const scene = readPayloadScene(artifacts.view_payload) ?? (normalizedRoute ? "agent_route" : "agent_candidates");
  const isRouteScene = scene === "agent_route";
  const hasRoute = isRouteScene && Boolean(normalizedRoute);
  const isRoutePending = isRouteScene && artifacts.route_pending && !normalizedRoute;
  const destination = artifacts.destination ?? findShop(artifacts.shops, selectedShopId) ?? artifacts.shops[0] ?? null;
  const selectedShop = findShop(artifacts.shops, selectedShopId) ?? destination ?? firstShopOnMap(artifacts.shops, engine);
  const selectedPoint = getArcadePointForEngine(selectedShop, engine);
  const destinationPoint = routeDestinationPoint(normalizedRoute, destination, engine);
  const clientOrigin = normalizePointForEngine(clientPoint(artifacts), engine);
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
    : `${artifacts.shops.length} 个候选机厅，${artifacts.shops.filter((shop) => getArcadePointForEngine(shop, engine)).length} 个可定位`;
  const mapCenter = hasRoute
    ? destinationPoint ?? routeOrigin ?? selectedPoint
    : selectedPoint ?? getArcadePointForEngine(firstShopOnMap(artifacts.shops, engine), engine);
  const mapZoom = hasRoute ? 13 : selectedPoint ? 14 : 11;

  const destinationId = shopIdOf(artifacts.destination);
  useEffect(() => {
    const nextSelected = defaultSelectedId(artifacts, engine);
    setSelectedShopId((current) => {
      if (current != null && artifacts.shops.some((shop) => shopIdOf(shop) === current)) {
        return current;
      }
      return nextSelected;
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps -- re-run only when the shops or destination change
  }, [destinationId, artifacts.shops, engine]);

  const handleMapStatusChange = useCallback((state: UnifiedMapStatus, message?: string) => {
    setMapStatus({ state, message: message ?? "" });
  }, []);

  const handleSelectShop = useCallback((shop: ArcadeSummary) => {
    setSelectedShopId(shopIdOf(shop));
  }, []);

  const handlePreviewSelectShop = useCallback(() => undefined, []);

  const actions = useMemo<MapAction[]>(() => {
    if (isRouteScene) {
      const target = destinationPoint;
      if (!target) {
        return [];
      }
      const destinationName = destination?.name ?? "目标机厅";
      const originName = artifacts.client_location?.region_text || artifacts.client_location?.formatted_address || "我的位置";
      if (engine === "maplibre") {
        return [
          {
            key: "route-google",
            label: "Google 地图导航",
            href: buildGoogleMapsNavigationUri({
              destination: target,
              destinationName,
              origin: routeOrigin,
              mode: normalizedRoute?.mode
            }),
            emphasis: "primary"
          },
          {
            key: "route-apple",
            label: "Apple 地图",
            href: buildAppleMapsNavigationUri({
              destination: target,
              destinationName,
              origin: routeOrigin,
              mode: normalizedRoute?.mode
            }),
            emphasis: "secondary"
          }
        ];
      }
      return [
        {
          key: "route-web",
          label: "网页打开",
          href: buildAmapNavigationUri({
            destination: target,
            destinationName,
            origin: routeOrigin,
            originName,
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
            originName,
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
    if (engine === "maplibre") {
      return [
        {
          key: "candidate-google",
          label: "Google 地图",
          href: buildGoogleMapsMarkerUri(selectedPoint),
          emphasis: "primary"
        },
        {
          key: "candidate-apple",
          label: "Apple 地图",
          href: buildAppleMapsMarkerUri(selectedPoint, selectedShop.name),
          emphasis: "secondary"
        }
      ];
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
    engine,
    isRouteScene,
    normalizedRoute?.mode,
    routeOrigin,
    selectedPoint,
    selectedShop
  ]);

  const mapStatusText = useMemo(() => {
    if (mapStatus.state === "disabled") {
      return mapStatus.message || (engine === "amap"
        ? "未配置高德地图 Web JS Key；已保留候选列表和高德跳转。"
        : "全球地图样式暂不可用；已保留候选列表和外跳导航。");
    }
    if (mapStatus.state === "error") {
      return mapStatus.message || "地图加载失败；已保留候选列表和跳转。";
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
    if (!hasRoute && !artifacts.shops.some((shop) => getArcadePointForEngine(shop, engine))) {
      return "候选机厅暂时没有可地图定位的坐标。";
    }
    if (!hasRoute) {
      const hiddenOnEngine = artifacts.shops.filter(
        (shop) => Boolean(getArcadeAnyPoint(shop)) && !getArcadePointForEngine(shop, engine)
      ).length;
      if (hiddenOnEngine > 0) {
        return `当前底图已按主要区域切换至高德地图，另有 ${hiddenOnEngine} 家境外机厅未在此底图展示。`;
      }
    }
    return "";
  }, [artifacts.route_pending, artifacts.shops, destinationPoint, engine, hasRoute, isRoutePending, mapStatus]);

  if (!hasMapContent(artifacts)) {
    return null;
  }

  if (variant === "preview") {
    return (
      <div className="relative" data-testid="map-preview">
        <UnifiedMapView
          engine={engine}
          center={mapCenter}
          zoom={mapZoom}
          fallbackRegionName={getFallbackRegionName(fallbackShop)}
          emptyMessage={hasRoute ? "路线地图" : "候选机厅地图"}
          onStatusChange={handleMapStatusChange}
          interactive={false}
          className="min-h-0 h-40 rounded-none border-0 sm:h-48"
          route={hasRoute ? normalizedRoute : null}
          shops={hasRoute || isRouteScene ? undefined : artifacts.shops}
          selectedShopId={selectedShopId}
          onSelectShop={handlePreviewSelectShop}
        />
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
          <div className={engine === "maplibre" ? "maplibre-canvas-shell" : "amap-canvas-shell"} data-testid="agent-route-pending">
            <div className={engine === "maplibre" ? "maplibre-empty-copy" : "amap-empty-copy"}>正在计算导航路线...</div>
          </div>
        ) : (
          <UnifiedMapView
            engine={engine}
            center={mapCenter}
            zoom={mapZoom}
            fallbackRegionName={getFallbackRegionName(fallbackShop)}
            emptyMessage={hasRoute ? "路线地图" : "候选机厅地图"}
            onStatusChange={handleMapStatusChange}
            route={hasRoute ? normalizedRoute : null}
            shops={hasRoute || isRouteScene ? undefined : artifacts.shops}
            selectedShopId={selectedShopId}
            onSelectShop={handleSelectShop}
          />
        )}
        {mapStatusText ? (
          <p className="mt-2 rounded-md bg-highlight-soft px-3 py-2 text-sm text-highlight-foreground">{mapStatusText}</p>
        ) : null}
      </div>

      {isRouteScene ? (
        <div className="grid gap-2 rounded-lg border bg-card p-3">
          <div className="flex items-start justify-between gap-2">
            <strong className="min-w-0 font-medium">{isRoutePending ? "正在准备导航" : destination?.name ?? "目标机厅"}</strong>
            {!isRoutePending && destination && shopIdOf(destination) !== null ? (
              <a
                href={arcadeDetailPath(shopIdOf(destination)!)}
                onClick={(event) => {
                  if (!onOpenShopDetail || !isPlainLeftClick(event)) {
                    return;
                  }
                  event.preventDefault();
                  onOpenShopDetail(destination);
                }}
                data-testid={`agent-route-detail-${shopIdOf(destination)}`}
                className="inline-flex shrink-0 items-center gap-0.5 rounded-md border bg-background px-2 py-1 text-xs font-medium text-primary transition-colors hover:bg-accent"
              >
                查看详情
                <ChevronRight className="size-3.5" aria-hidden="true" />
              </a>
            ) : null}
          </div>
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
            const mapped = Boolean(getArcadePointForEngine(shop, engine));
            const shopId = shopIdOf(shop);
            const active = shopId !== null && shopId === selectedShopId;
            return (
              <li key={shopId ?? shop.name}>
                <div
                  className={cn(
                    "flex items-center gap-2 rounded-lg border bg-card transition hover:border-primary/40",
                    active && "border-primary/60 ring-2 ring-primary/15"
                  )}
                >
                  <button
                    type="button"
                    aria-pressed={active}
                    onClick={() => setSelectedShopId(shopId)}
                    data-testid={`agent-candidate-${shopId}`}
                    className="grid min-w-0 flex-1 gap-0.5 px-3 py-2 text-left"
                  >
                    <b className="truncate font-medium">{shop.name}</b>
                    <span className="truncate text-sm text-muted-foreground">{shop.address || "暂无地址"}</span>
                    <small className="text-xs text-muted-foreground">{mapped ? "地图已定位" : "暂无地图定位"}</small>
                  </button>
                  {shopId !== null ? (
                    <a
                      href={arcadeDetailPath(shopId)}
                      onClick={(event) => {
                        if (!onOpenShopDetail || !isPlainLeftClick(event)) {
                          return;
                        }
                        event.preventDefault();
                        onOpenShopDetail(shop);
                      }}
                      data-testid={`agent-candidate-detail-${shopId}`}
                      className="mr-2 inline-flex shrink-0 items-center gap-0.5 rounded-md border bg-background px-2 py-1 text-xs font-medium text-primary transition-colors hover:bg-accent"
                    >
                      查看详情
                      <ChevronRight className="size-3.5" aria-hidden="true" />
                    </a>
                  ) : null}
                </div>
              </li>
            );
          })}
        </ul>
      )}
      <MapActionBar actions={actions} />
    </section>
  );
});
