import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ArrowLeft, Clock, Info, Loader2, MapPin, RotateCcw, TrainFront } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { cn } from "@/lib/utils";
import { getArcadeDetail } from "../../api/arcadeApi";
import { convertClientLocationToGcj02, geocodeAddressToGcj02 } from "../../lib/amap/coords";
import { buildAmapMarkerUri, buildAmapNavigationUri } from "../../lib/amap/uri";
import { warmupClientLocationCache } from "../../lib/clientLocation";
import { arcadeMapEngine, getArcadePointForEngine, normalizePointForEngine } from "../../lib/map/coords";
import type { AmapRuntime } from "../../lib/map/runtime";
import {
  buildAppleMapsMarkerUri,
  buildGoogleMapsMarkerUri,
  buildGoogleMapsNavigationUri
} from "../../lib/map/uri";
import { sanitizeArcadeCommentHtml } from "../../lib/sanitizeArcadeComment";
import { shopIdOf } from "../../lib/shopId";
import { isPlainLeftClick } from "../../lib/viewMode";
import { useAppStore } from "../../stores/appStore";
import { useArcadeBrowserStore } from "../../stores/arcadeBrowserStore";
import type { ArcadeDetail, ArcadeTitleSummary, GeoPoint } from "../../types";
import { MapActionBar, type MapAction } from "../map/MapActionBar";
import { UnifiedMapView, type UnifiedMapStatus } from "../map/UnifiedMapView";
import { ArcadeTitleIcon, ArcadeTitleStrip } from "./ArcadeTitleIcon";
import {
  formatOpeningHours,
  getArcadeFallbackRegionName,
  getArcadeRegionParts,
  getArcadeRegionZoom,
  getKnownRegionCenter,
  isArcadeDetail
} from "./arcadeBrowserUtils";

type SelectedRegionPoint = {
  shopId: number;
  query: string;
  label: string;
  point: GeoPoint;
};

type ArcadeMapStatus = {
  state: UnifiedMapStatus;
  message: string;
};

type ArcadeDetailPageProps = {
  shopId: number | null;
  rawShopId: string;
};

export function ArcadeDetailPage({ shopId, rawShopId }: ArcadeDetailPageProps) {
  const storedDetail = useArcadeBrowserStore((state) => state.detail);
  const previewArcade = useArcadeBrowserStore((state) => state.previewArcade);
  const pagedItems = useArcadeBrowserStore((state) => state.paged.items);
  const clientLocation = useArcadeBrowserStore((state) => state.clientLocation);

  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState("");
  const [mapRuntime, setMapRuntime] = useState<AmapRuntime | null>(null);
  const [mapStatus, setMapStatus] = useState<ArcadeMapStatus>({ state: "idle", message: "" });
  const [clientOriginGcj, setClientOriginGcj] = useState<GeoPoint | null>(null);
  const [selectedRegionPoint, setSelectedRegionPoint] = useState<SelectedRegionPoint | null>(null);
  const requestIdRef = useRef(0);

  const matchedDetail: ArcadeDetail | null =
    shopId !== null && shopIdOf(storedDetail) === shopId ? storedDetail : null;

  const fallbackSummary = useMemo(() => {
    if (shopId === null) {
      return null;
    }
    if (shopIdOf(previewArcade) === shopId) {
      return previewArcade;
    }
    return pagedItems.find((item) => shopIdOf(item) === shopId) ?? null;
  }, [pagedItems, previewArcade, shopId]);

  const loadDetail = useCallback(async (targetId: number) => {
    const requestId = ++requestIdRef.current;
    setDetailLoading(true);
    setDetailError("");
    try {
      const payload = await getArcadeDetail(targetId);
      if (requestId !== requestIdRef.current) {
        return;
      }
      useArcadeBrowserStore.getState().setDetail(payload);
    } catch (err) {
      if (requestId !== requestIdRef.current) {
        return;
      }
      setDetailError(err instanceof Error ? err.message : "加载机厅详情失败");
    } finally {
      if (requestId === requestIdRef.current) {
        setDetailLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    setMapStatus({ state: "idle", message: "" });
    setSelectedRegionPoint(null);
    setDetailError("");

    if (shopId === null) {
      requestIdRef.current += 1;
      setDetailLoading(false);
      return;
    }

    if (shopIdOf(useArcadeBrowserStore.getState().detail) === shopId) {
      setDetailLoading(false);
      return;
    }

    void loadDetail(shopId);
  }, [loadDetail, shopId]);

  useEffect(() => {
    let cancelled = false;

    async function refreshClientLocation() {
      const location = await warmupClientLocationCache();
      if (!cancelled && location) {
        useArcadeBrowserStore.getState().setClientLocation(location);
      }
    }

    void refreshClientLocation();
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    let cancelled = false;

    async function resolveOrigin() {
      if (!clientLocation) {
        setClientOriginGcj(null);
        return;
      }
      const point = await convertClientLocationToGcj02(mapRuntime?.AMap, clientLocation);
      if (!cancelled) {
        setClientOriginGcj(point);
      }
    }

    void resolveOrigin();
    return () => {
      cancelled = true;
    };
  }, [clientLocation, mapRuntime]);

  const selectedArcade = matchedDetail ?? fallbackSummary;
  const selectedDetail = isArcadeDetail(selectedArcade) ? selectedArcade : null;
  const selectedEngine = useMemo(() => arcadeMapEngine(selectedArcade), [selectedArcade]);
  const selectedCatalogPoint = getArcadePointForEngine(selectedArcade, selectedEngine);
  const selectedKnownRegionCenter = useMemo(() => getKnownRegionCenter(selectedArcade), [selectedArcade]);
  const selectedRegionParts = useMemo(() => getArcadeRegionParts(selectedArcade), [selectedArcade]);
  const selectedRegionQuery = selectedRegionParts.join("");
  const selectedRegionLabel = selectedRegionParts.join(" / ");
  const selectedFallbackRegionName = useMemo(() => getArcadeFallbackRegionName(selectedArcade), [selectedArcade]);

  useEffect(() => {
    let cancelled = false;

    async function resolveSelectedRegionPoint() {
      setSelectedRegionPoint(null);
      if (
        selectedCatalogPoint
        || !selectedArcade
        || !selectedRegionQuery
        || selectedEngine !== "amap"
        || !mapRuntime?.AMap
      ) {
        return;
      }
      const point = await geocodeAddressToGcj02(mapRuntime.AMap, selectedRegionQuery, selectedArcade.city_name);
      if (!cancelled && point) {
        setSelectedRegionPoint({
          shopId: shopIdOf(selectedArcade) ?? 0,
          query: selectedRegionQuery,
          label: selectedRegionLabel,
          point
        });
      }
    }

    void resolveSelectedRegionPoint();
    return () => {
      cancelled = true;
    };
  }, [mapRuntime, selectedArcade, selectedCatalogPoint, selectedEngine, selectedRegionLabel, selectedRegionQuery]);

  let selectedRegionCenterPoint: GeoPoint | null = null;
  if (
    selectedRegionPoint
    && selectedRegionPoint.shopId === shopIdOf(selectedArcade)
    && selectedRegionPoint.query === selectedRegionQuery
  ) {
    selectedRegionCenterPoint = normalizePointForEngine(selectedRegionPoint.point, selectedEngine);
  }

  const selectedPoint = selectedCatalogPoint;
  const mapCenter =
    selectedPoint
    ?? selectedRegionCenterPoint
    ?? normalizePointForEngine(selectedKnownRegionCenter, selectedEngine);
  const mapZoom = selectedPoint ? 15 : getArcadeRegionZoom(selectedArcade);

  const handleMapStatusChange = useCallback((state: UnifiedMapStatus, message?: string) => {
    setMapStatus({ state, message: message ?? "" });
  }, []);

  const handleBackToList = useCallback((event: React.MouseEvent<HTMLAnchorElement>) => {
    if (!isPlainLeftClick(event)) {
      return;
    }
    event.preventDefault();
    useAppStore.getState().setViewMode("arcades");
  }, []);

  const actions = useMemo<MapAction[]>(() => {
    if (!selectedPoint || !selectedArcade) {
      return [];
    }

    const clientOrigin: GeoPoint | null = clientLocation
      ? {
          lng: clientLocation.lng,
          lat: clientLocation.lat,
          coord_system: "wgs84",
          source: "client",
          precision: "approx"
        }
      : null;

    if (selectedEngine === "maplibre") {
      const originWgs = normalizePointForEngine(clientOrigin, "maplibre");
      return [
        {
          key: "view",
          label: "Google 地图",
          href: buildGoogleMapsMarkerUri(selectedPoint),
          emphasis: "secondary"
        },
        {
          key: "navigate",
          label: "Google 导航",
          href: buildGoogleMapsNavigationUri({
            destination: selectedPoint,
            destinationName: selectedArcade.name,
            origin: originWgs,
            mode: "walk"
          }),
          emphasis: "primary"
        },
        {
          key: "apple",
          label: "Apple 地图",
          href: buildAppleMapsMarkerUri(selectedPoint, selectedArcade.name),
          emphasis: "secondary"
        }
      ];
    }

    const origin = clientOriginGcj ?? normalizePointForEngine(clientOrigin, "amap");
    const markerHref = buildAmapMarkerUri({
      point: selectedPoint,
      name: selectedArcade.name
    });
    const navHref = buildAmapNavigationUri({
      destination: selectedPoint,
      destinationName: selectedArcade.name,
      origin,
      originName: clientLocation?.region_text || clientLocation?.formatted_address || "我的位置",
      mode: "walk"
    });

    return [
      {
        key: "view",
        label: "在高德查看",
        href: markerHref,
        emphasis: "secondary"
      },
      {
        key: "navigate",
        label: "高德导航",
        href: navHref,
        emphasis: "primary"
      }
    ];
  }, [clientLocation, clientOriginGcj, selectedArcade, selectedEngine, selectedPoint]);

  const mapStatusText = useMemo(() => {
    if (!selectedArcade) {
      return "";
    }
    if (mapStatus.state === "disabled") {
      return mapStatus.message || (selectedEngine === "amap"
        ? "未配置高德地图 Web JS Key；已保留详情与高德导航。"
        : "全球地图样式暂不可用；已保留详情和外跳导航。");
    }
    if (mapStatus.state === "error") {
      return mapStatus.message || "地图加载失败；已保留详情和导航。";
    }
    if (mapStatus.state === "loading") {
      return "地图加载中...";
    }
    if (!selectedPoint && (mapCenter || selectedRegionLabel)) {
      return `该机厅暂无精确定位，地图已停在 ${selectedRegionPoint?.label || selectedRegionLabel}`;
    }
    if (!selectedPoint) {
      return "该机厅暂时没有可用地图定位";
    }
    return "";
  }, [mapCenter, mapStatus, selectedArcade, selectedEngine, selectedPoint, selectedRegionLabel, selectedRegionPoint?.label]);

  const openingHours = formatOpeningHours(
    selectedDetail?.opening_hours,
    selectedArcade?.start_time,
    selectedArcade?.end_time
  );

  const commentMarkup = useMemo(() => {
    if (!selectedDetail?.comment_html) {
      return null;
    }
    return sanitizeArcadeCommentHtml(selectedDetail.comment_html) || "暂无备注";
  }, [selectedDetail?.comment_html]);

  const positionHint = selectedPoint
    ? null
    : mapCenter || selectedRegionLabel
      ? `该机厅暂时没有精确地图坐标，地图已停在 ${selectedRegionPoint?.label || selectedRegionLabel}`
      : "该机厅暂时没有可用地图坐标";

  const mapped = Boolean(selectedPoint);

  const overviewTitles = useMemo<ArcadeTitleSummary[]>(() => {
    if (selectedArcade?.titles?.length) {
      return selectedArcade.titles;
    }
    if (!selectedDetail?.arcades?.length) {
      return [];
    }
    const aggregated = new Map<string, ArcadeTitleSummary>();
    for (const item of selectedDetail.arcades) {
      const name = item.title_name?.trim();
      if (!name) {
        continue;
      }
      const existing = aggregated.get(name);
      const qty = typeof item.quantity === "number" ? item.quantity : null;
      if (!existing) {
        aggregated.set(name, { title_name: name, quantity: qty });
      } else if (qty !== null) {
        aggregated.set(name, {
          ...existing,
          quantity: (existing.quantity ?? 0) + qty
        });
      }
    }
    return Array.from(aggregated.values());
  }, [selectedArcade?.titles, selectedDetail?.arcades]);

  return (
    <div className="min-h-0 flex-1 overflow-y-auto">
      <div className="mx-auto flex w-full max-w-6xl flex-col gap-5 p-4 sm:p-6">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <Button asChild variant="outline" size="sm" className="bg-card">
            <a href="/arcades" onClick={handleBackToList} data-testid="arcade-detail-back">
              <ArrowLeft aria-hidden="true" />
              返回机厅查找
            </a>
          </Button>
          {shopId !== null ? (
            <span className="text-xs text-muted-foreground">机厅编号 #{shopId}</span>
          ) : null}
        </div>

        {shopId === null ? (
          <Card className="items-start gap-3 p-6" data-testid="arcade-detail-error">
            <h2 className="text-base font-semibold">无效的机厅编号</h2>
            <p className="text-sm text-muted-foreground">无法解析路径中的机厅编号“{rawShopId}”，请从机厅列表重新选择。</p>
            <Button asChild size="sm">
              <a href="/arcades" onClick={handleBackToList}>返回机厅查找</a>
            </Button>
          </Card>
        ) : null}

        {shopId !== null && detailLoading && !selectedArcade ? (
          <Card className="flex-row items-center justify-center gap-2 p-10 text-sm text-muted-foreground">
            <Loader2 className="size-4 animate-spin" aria-hidden="true" />
            正在加载机厅详情...
          </Card>
        ) : null}

        {shopId !== null && detailError && !selectedArcade ? (
          <Card className="items-start gap-3 p-6" data-testid="arcade-detail-error">
            <h2 className="text-base font-semibold">加载机厅详情失败</h2>
            <p className="text-sm text-destructive">{detailError}</p>
            <div className="flex flex-wrap gap-2">
              <Button type="button" variant="outline" size="sm" className="bg-card" onClick={() => void loadDetail(shopId)}>
                <RotateCcw aria-hidden="true" />
                重试
              </Button>
              <Button asChild size="sm">
                <a href="/arcades" onClick={handleBackToList}>返回机厅查找</a>
              </Button>
            </div>
          </Card>
        ) : null}

        {selectedArcade ? (
          <>
            <Card className="gap-4 p-5 sm:p-6">
              <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
                <div className="min-w-0 grid gap-2">
                  <h2 className="text-xl font-semibold tracking-tight sm:text-2xl" data-testid="browser-detail-title">
                    {selectedArcade.name}
                  </h2>
                  {selectedRegionLabel ? (
                    <p className="text-xs text-muted-foreground">{selectedRegionLabel}</p>
                  ) : null}
                  <ArcadeTitleStrip
                    titles={overviewTitles}
                    arcadeCount={selectedArcade.arcade_count}
                    maxVisible={12}
                    size="sm"
                  />
                </div>
                <Badge
                  variant="outline"
                  className={cn(
                    "w-fit shrink-0 font-normal",
                    mapped ? "border-primary/30 bg-accent text-primary" : "text-muted-foreground"
                  )}
                >
                  {mapped ? <MapPin aria-hidden="true" /> : null}
                  {mapped ? "地图已定位" : "暂无地图定位"}
                </Badge>
              </div>

              <div className="grid gap-2.5 border-t pt-4 text-sm">
                <div className="flex items-start gap-2.5">
                  <MapPin className="mt-0.5 size-4 shrink-0 text-primary" aria-hidden="true" />
                  <p className="min-w-0 break-words">{selectedArcade.address || "暂无地址"}</p>
                </div>
                <div className="flex items-start gap-2.5 text-muted-foreground">
                  <TrainFront className="mt-0.5 size-4 shrink-0 text-primary/80" aria-hidden="true" />
                  <p className="min-w-0 break-words">{selectedArcade.transport || "暂无交通信息"}</p>
                </div>
                {openingHours.length ? (
                  <div className="flex items-start gap-2.5 text-muted-foreground">
                    <Clock className="mt-0.5 size-4 shrink-0 text-primary/80" aria-hidden="true" />
                    <p className="min-w-0 break-words" data-testid="arcade-opening-hours">
                      营业时间：{openingHours.join("；")}
                    </p>
                  </div>
                ) : null}
              </div>

              {selectedDetail ? (
                <div
                  className="flex min-w-0 gap-2.5 rounded-lg bg-muted px-3.5 py-3 text-sm"
                  data-testid="arcade-detail-comment"
                >
                  <Info className="mt-0.5 size-4 shrink-0 text-primary" aria-hidden="true" />
                  {commentMarkup ? (
                    <span
                      className="min-w-0 break-words [&_a]:font-medium [&_a]:text-primary [&_a]:underline [&_a]:underline-offset-2"
                      data-testid="arcade-detail-comment-html"
                      dangerouslySetInnerHTML={{ __html: commentMarkup }}
                    />
                  ) : (
                    <span className="min-w-0 whitespace-pre-wrap break-words">{selectedDetail.comment || "暂无备注"}</span>
                  )}
                </div>
              ) : null}

              {detailError && shopId !== null ? (
                <div className="flex flex-wrap items-center justify-between gap-2 rounded-md bg-destructive/10 px-3 py-2 text-sm text-destructive">
                  <span>{detailError}</span>
                  <Button type="button" variant="outline" size="xs" className="bg-card text-foreground" onClick={() => void loadDetail(shopId)}>
                    重试
                  </Button>
                </div>
              ) : null}
            </Card>

            <div className="grid gap-5 lg:grid-cols-[minmax(0,1.05fr)_minmax(0,1fr)] lg:items-start">
              <Card className="gap-3 p-4 sm:p-5 lg:sticky lg:top-5">
                <div className="flex flex-wrap items-baseline justify-between gap-2">
                  <h3 className="text-sm font-semibold">位置地图</h3>
                  {selectedRegionLabel ? (
                    <span className="text-xs text-muted-foreground">{selectedRegionLabel}</span>
                  ) : null}
                </div>

                <div className="relative">
                  <UnifiedMapView
                    engine={selectedEngine}
                    center={mapCenter}
                    zoom={mapZoom}
                    fallbackRegionName={selectedFallbackRegionName}
                    emptyMessage="等待地图就绪"
                    className="min-h-[320px] sm:min-h-[380px] lg:min-h-[420px]"
                    onStatusChange={handleMapStatusChange}
                    onAmapRuntimeChange={setMapRuntime}
                    shop={selectedArcade}
                    point={selectedPoint}
                    selectedShopId={shopId}
                  />
                  {mapStatusText ? (
                    <p className="mt-2 rounded-md bg-highlight-soft px-3 py-2 text-sm text-highlight-foreground">
                      {mapStatusText}
                    </p>
                  ) : null}
                </div>

                {positionHint ? <p className="text-xs text-muted-foreground">{positionHint}</p> : null}
                <MapActionBar actions={actions} />
              </Card>

              <Card className="gap-4 p-4 sm:p-5">
                {selectedDetail ? (
                  <>
                    <h3 className="text-sm font-semibold">机台信息（{selectedDetail.arcades.length}）</h3>
                    {selectedDetail.arcades.length > 0 ? (
                      <ul className="grid gap-2.5" data-testid="arcade-title-list">
                        {selectedDetail.arcades.map((item, idx) => (
                          <li
                            key={`${item.title_id ?? "title"}-${idx}`}
                            className="flex items-start gap-3 rounded-lg border bg-card px-3.5 py-3 text-sm"
                          >
                            <ArcadeTitleIcon
                              titleName={item.title_name}
                              size="lg"
                              fallbackStyle="tile"
                            />
                            <div className="min-w-0 flex-1 grid gap-1">
                              <b className="font-medium text-foreground">{item.title_name || "未知机种"}</b>
                              <div className="flex flex-wrap items-baseline gap-x-4 gap-y-1 text-xs text-muted-foreground">
                                <span>数量：{item.quantity ?? "-"}</span>
                                <span>版本：{item.version || "-"}</span>
                                {item.coin != null && String(item.coin).trim() !== "" ? (
                                  <span>币数：{item.coin}</span>
                                ) : null}
                              </div>
                              {item.comment ? (
                                <p className="text-xs text-muted-foreground">{item.comment}</p>
                              ) : null}
                            </div>
                          </li>
                        ))}
                      </ul>
                    ) : (
                      <p className="text-sm text-muted-foreground">暂无机台登记信息。</p>
                    )}
                  </>
                ) : (
                  <p className="flex items-center gap-2 text-sm text-muted-foreground">
                    <Loader2 className="size-4 animate-spin" aria-hidden="true" />
                    正在加载详细机台信息...
                  </p>
                )}
              </Card>
            </div>
          </>
        ) : null}
      </div>
    </div>
  );
}
