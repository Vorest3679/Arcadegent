import { FormEvent, useCallback, useEffect, useMemo, useRef } from "react";
import { getArcadeDetail, listArcades, listCities, listCounties, listProvinces } from "../api/arcadeApi";
import { convertClientLocationToGcj02, geocodeAddressToGcj02 } from "../lib/amap/coords";
import { buildAmapMarkerUri, buildAmapNavigationUri } from "../lib/amap/uri";
import { arcadeMapEngine, getArcadePointForEngine, normalizePointForEngine } from "../lib/map/coords";
import {
  buildAppleMapsMarkerUri,
  buildGoogleMapsMarkerUri,
  buildGoogleMapsNavigationUri
} from "../lib/map/uri";
import { warmupClientLocationCache } from "../lib/clientLocation";
import { shopIdOf } from "../lib/shopId";
import { useArcadeBrowserStore } from "../stores/arcadeBrowserStore";
import type { ArcadeSummary, GeoPoint } from "../types";
import { ArcadeDetailPanel, type ArcadeDetailViewModel } from "./arcade/ArcadeDetailPanel";
import { ArcadeSearchPanel } from "./arcade/ArcadeSearchPanel";
import {
  getArcadeFallbackRegionName,
  getArcadeRegionParts,
  getArcadeRegionZoom,
  getKnownRegionCenter,
  isArcadeDetail
} from "./arcade/arcadeBrowserUtils";
import type { MapAction } from "./map/MapActionBar";

const PAGE_SIZE = 20;

export function ArcadeBrowser() {
  const provinceCode = useArcadeBrowserStore((state) => state.provinceCode);
  const cityCode = useArcadeBrowserStore((state) => state.cityCode);
  const paged = useArcadeBrowserStore((state) => state.paged);
  const detail = useArcadeBrowserStore((state) => state.detail);
  const detailError = useArcadeBrowserStore((state) => state.detailError);
  const selectedShopId = useArcadeBrowserStore((state) => state.selectedShopId);
  const mapRuntime = useArcadeBrowserStore((state) => state.mapRuntime);
  const mapStatus = useArcadeBrowserStore((state) => state.mapStatus);
  const clientLocation = useArcadeBrowserStore((state) => state.clientLocation);
  const clientOriginGcj = useArcadeBrowserStore((state) => state.clientOriginGcj);
  const selectedRegionPoint = useArcadeBrowserStore((state) => state.selectedRegionPoint);
  const detailRequestIdRef = useRef(0);

  useEffect(() => {
    let cancelled = false;

    async function loadProvinces() {
      const rows = await listProvinces();
      if (!cancelled) {
        useArcadeBrowserStore.getState().setProvinces(rows);
      }
    }

    void loadProvinces();
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (!provinceCode) {
      const store = useArcadeBrowserStore.getState();
      store.setCities([]);
      store.setCounties([]);
      return;
    }

    let cancelled = false;
    async function loadCities() {
      const rows = await listCities(provinceCode);
      if (!cancelled) {
        useArcadeBrowserStore.getState().setCities(rows);
      }
    }

    void loadCities();
    return () => {
      cancelled = true;
    };
  }, [provinceCode]);

  useEffect(() => {
    if (!cityCode) {
      useArcadeBrowserStore.getState().setCounties([]);
      return;
    }

    let cancelled = false;
    async function loadCounties() {
      const rows = await listCounties(cityCode);
      if (!cancelled) {
        useArcadeBrowserStore.getState().setCounties(rows);
      }
    }

    void loadCounties();
    return () => {
      cancelled = true;
    };
  }, [cityCode]);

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
      const store = useArcadeBrowserStore.getState();
      if (!clientLocation) {
        store.setClientOriginGcj(null);
        return;
      }
      const point = await convertClientLocationToGcj02(mapRuntime?.AMap, clientLocation);
      if (!cancelled) {
        store.setClientOriginGcj(point);
      }
    }

    void resolveOrigin();
    return () => {
      cancelled = true;
    };
  }, [clientLocation, mapRuntime]);

  const selectedSummary = useMemo(
    () => paged.items.find((item) => shopIdOf(item) === selectedShopId) ?? null,
    [paged.items, selectedShopId]
  );

  const loadDetailForItem = useCallback(async (item: ArcadeSummary) => {
    const requestId = ++detailRequestIdRef.current;
    const store = useArcadeBrowserStore.getState();
    store.setDetailLoading(true);
    store.setDetailError("");
    try {
      const payload = await getArcadeDetail(item.id);
      if (requestId !== detailRequestIdRef.current) {
        return;
      }
      useArcadeBrowserStore.getState().setDetail(payload);
    } catch (err) {
      if (requestId !== detailRequestIdRef.current) {
        return;
      }
      const latestStore = useArcadeBrowserStore.getState();
      latestStore.setDetailError(err instanceof Error ? err.message : "加载机厅详情失败");
      latestStore.setDetail(null);
    } finally {
      if (requestId === detailRequestIdRef.current) {
        useArcadeBrowserStore.getState().setDetailLoading(false);
      }
    }
  }, []);

  const detailShopId = shopIdOf(detail);
  const selectShop = useCallback(async (item: ArcadeSummary) => {
    const itemId = shopIdOf(item);
    useArcadeBrowserStore.getState().setSelectedShopId(itemId);
    if (detailShopId === itemId && !detailError) {
      return;
    }
    await loadDetailForItem(item);
  }, [detailShopId, detailError, loadDetailForItem]);

  async function runSearch(page = 1): Promise<void> {
    const state = useArcadeBrowserStore.getState();
    state.setLoading(true);
    state.setError("");

    try {
      const legacyKeyword = [state.shopName, state.titleName].filter(Boolean).join(" ");
      const payload = await listArcades({
        keyword: legacyKeyword,
        shop_name: state.shopName,
        title_name: state.titleName || undefined,
        province_code: state.provinceCode || undefined,
        city_code: state.cityCode || undefined,
        county_code: state.countyCode || undefined,
        has_arcades: state.hasArcadesOnly ? true : undefined,
        sort_by: state.sortBy,
        sort_order: state.sortOrder,
        sort_title_name: state.sortBy === "title_quantity" ? state.titleName || undefined : undefined,
        origin_lng: state.sortBy === "distance" ? state.clientLocation?.lng : undefined,
        origin_lat: state.sortBy === "distance" ? state.clientLocation?.lat : undefined,
        origin_coord_system: state.sortBy === "distance" ? "wgs84" : undefined,
        page,
        page_size: PAGE_SIZE
      });
      const latestStore = useArcadeBrowserStore.getState();
      latestStore.setPaged(payload);

      const existing = payload.items.find((item) => shopIdOf(item) === latestStore.selectedShopId) ?? null;
      if (!existing) {
        detailRequestIdRef.current += 1;
        latestStore.setSelectedShopId(null);
        latestStore.setDetail(null);
        latestStore.setDetailError("");
        latestStore.setDetailLoading(false);
        latestStore.setSelectedRegionPoint(null);
        latestStore.setMapStatus("idle");
        return;
      }
      latestStore.setSelectedShopId(shopIdOf(existing));
      if (shopIdOf(latestStore.detail) !== shopIdOf(existing) || latestStore.detailError) {
        await loadDetailForItem(existing);
      }
    } catch (err) {
      useArcadeBrowserStore.getState().setError(err instanceof Error ? err.message : "检索机厅失败");
    } finally {
      useArcadeBrowserStore.getState().setLoading(false);
    }
  }

  useEffect(() => {
    void runSearch(1);
  }, []);

  async function onSubmit(event: FormEvent): Promise<void> {
    event.preventDefault();
    await runSearch(1);
  }

  const selectedArcade = detail && detailShopId === selectedShopId ? detail : selectedSummary;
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
      useArcadeBrowserStore.getState().setSelectedRegionPoint(null);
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
        useArcadeBrowserStore.getState().setSelectedRegionPoint({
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
  const handleMarkerSelect = useCallback((item: ArcadeSummary) => {
    void selectShop(item);
  }, [selectShop]);

  const pageHint = useMemo(() => {
    if (paged.total <= 0) {
      return "暂无结果";
    }
    const start = (paged.page - 1) * paged.page_size + 1;
    const end = Math.min(paged.total, paged.page * paged.page_size);
    return `${start}-${end} / ${paged.total}`;
  }, [paged]);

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
      return "选择一个机厅后加载地图";
    }
    if (mapStatus.state === "disabled") {
      return mapStatus.message || (selectedEngine === "amap"
        ? "未配置高德地图 Web JS Key；已保留列表和高德导航。"
        : "全球地图样式暂不可用；已保留列表和外跳导航。");
    }
    if (mapStatus.state === "error") {
      return mapStatus.message || "地图加载失败；已保留列表和导航。";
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

  const detailView = useMemo<ArcadeDetailViewModel>(() => ({
    engine: selectedEngine,
    mapCenter,
    mapZoom,
    fallbackRegionName: selectedFallbackRegionName,
    selectedPoint,
    selectedRegionLabel,
    selectedRegionPoint,
    mapStatusText,
    actions
  }), [
    actions,
    mapCenter,
    mapStatusText,
    mapZoom,
    selectedEngine,
    selectedFallbackRegionName,
    selectedPoint,
    selectedRegionLabel,
    selectedRegionPoint
  ]);

  return (
    <div className="min-h-0 flex-1 overflow-y-auto">
      <div className="mx-auto grid w-full max-w-7xl gap-4 p-4 sm:p-6 lg:grid-cols-[minmax(0,1.05fr)_minmax(0,1fr)] lg:items-start">
        <p className="text-sm text-muted-foreground lg:col-span-2">
          筛选机厅、在地图上看点位，并直接跳转到地图导航。
        </p>
        <ArcadeSearchPanel
          pageHint={pageHint}
          onSubmit={onSubmit}
          onSelectShop={(item) => void selectShop(item)}
          onSearchPage={(page) => void runSearch(page)}
        />
        <ArcadeDetailPanel
          selectedArcade={selectedArcade}
          selectedDetail={selectedDetail}
          view={detailView}
          onMarkerSelect={handleMarkerSelect}
        />
      </div>
    </div>
  );
}
