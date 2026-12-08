import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { getArcadeDetail } from "@/api/arcadeApi";
import { convertClientLocationToGcj02, geocodeAddressToGcj02 } from "@/lib/amap/coords";
import { buildAmapMarkerUri, buildAmapNavigationUri } from "@/lib/amap/uri";
import { warmupClientLocationCache } from "@/lib/clientLocation";
import { toUserErrorText } from "@/lib/errorText";
import { arcadeMapEngine, getArcadePointForEngine, normalizePointForEngine } from "@/lib/map/coords";
import type { AmapRuntime } from "@/lib/map/runtime";
import {
  buildAppleMapsMarkerUri,
  buildGoogleMapsMarkerUri,
  buildGoogleMapsNavigationUri
} from "@/lib/map/uri";
import { sanitizeArcadeCommentHtml } from "@/lib/sanitizeArcadeComment";
import { shopIdOf } from "@/lib/shopId";
import { isPlainLeftClick } from "@/lib/viewMode";
import { useAppStore } from "@/stores/appStore";
import { useArcadeBrowserStore } from "@/stores/arcadeBrowserStore";
import type { ArcadeDetail, ArcadeTitleSummary, GeoPoint } from "@/types";
import type { MapAction } from "../map/MapActionBar";
import type { UnifiedMapStatus } from "../map/UnifiedMapView";
import {
  formatOpeningHours,
  formatSourceLabel,
  formatUpdatedDate,
  getArcadeFallbackRegionName,
  getArcadeRegionParts,
  getArcadeRegionZoom,
  getKnownRegionCenter,
  getSafeExternalUrl,
  getTotalMachineCount,
  isArcadeDetail
} from "@/lib/arcadeBrowserUtils";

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

async function copyTextToClipboard(text: string): Promise<boolean> {
  if (!text) {
    return false;
  }
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    // Fallback below when Clipboard API is unavailable.
  }
  try {
    const textarea = document.createElement("textarea");
    textarea.value = text;
    textarea.setAttribute("readonly", "");
    textarea.style.position = "fixed";
    textarea.style.opacity = "0";
    document.body.appendChild(textarea);
    textarea.select();
    const ok = document.execCommand("copy");
    document.body.removeChild(textarea);
    return ok;
  } catch {
    return false;
  }
}

export function useArcadeDetailController(shopId: number | null) {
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
  const [copiedField, setCopiedField] = useState<"address" | "link" | null>(null);
  const requestIdRef = useRef(0);
  const copyTimerRef = useRef<number | null>(null);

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
      setDetailError(toUserErrorText(err, "请稍后重试。"));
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

  useEffect(() => () => {
    if (copyTimerRef.current !== null) {
      window.clearTimeout(copyTimerRef.current);
    }
  }, []);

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
  const selectedPoint = getArcadePointForEngine(selectedArcade, selectedEngine);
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
        selectedPoint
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
  }, [mapRuntime, selectedArcade, selectedEngine, selectedPoint, selectedRegionLabel, selectedRegionQuery]);

  let selectedRegionCenterPoint: GeoPoint | null = null;
  if (
    selectedRegionPoint
    && selectedRegionPoint.shopId === shopIdOf(selectedArcade)
    && selectedRegionPoint.query === selectedRegionQuery
  ) {
    selectedRegionCenterPoint = normalizePointForEngine(selectedRegionPoint.point, selectedEngine);
  }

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

  const handleCopy = useCallback(async (kind: "address" | "link", value: string) => {
    const ok = await copyTextToClipboard(value);
    if (!ok) {
      return;
    }
    setCopiedField(kind);
    if (copyTimerRef.current !== null) {
      window.clearTimeout(copyTimerRef.current);
    }
    copyTimerRef.current = window.setTimeout(() => {
      setCopiedField((current) => (current === kind ? null : current));
    }, 2000);
  }, []);

  const handleAskAgentRoute = useCallback(() => {
    if (!selectedArcade) {
      return;
    }
    const regionPrefix = selectedRegionParts.length > 0 ? `（${selectedRegionParts.join(" ")}）` : "";
    useAppStore.getState().setInputValue(
      `请帮我规划前往「${selectedArcade.name}」${regionPrefix}的路线，并介绍一下这家机厅的机台和游玩建议。`
    );
    useAppStore.getState().setViewMode("chat");
  }, [selectedArcade, selectedRegionParts]);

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
    return [
      {
        key: "view",
        label: "在高德查看",
        href: buildAmapMarkerUri({ point: selectedPoint, name: selectedArcade.name }),
        emphasis: "secondary"
      },
      {
        key: "navigate",
        label: "高德导航",
        href: buildAmapNavigationUri({
          destination: selectedPoint,
          destinationName: selectedArcade.name,
          origin,
          originName: clientLocation?.region_text || clientLocation?.formatted_address || "我的位置",
          mode: "walk"
        }),
        emphasis: "primary"
      }
    ];
  }, [clientLocation, clientOriginGcj, selectedArcade, selectedEngine, selectedPoint]);

  const primaryNavAction = useMemo(
    () => actions.find((action) => action.emphasis === "primary") ?? actions[0] ?? null,
    [actions]
  );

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

  const positionHint = selectedPoint
    ? null
    : mapCenter || selectedRegionLabel
      ? `该机厅暂时没有精确地图坐标，地图已停在 ${selectedRegionPoint?.label || selectedRegionLabel}`
      : "该机厅暂时没有可用地图坐标";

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

  const priceText =
    selectedArcade?.price !== null
    && selectedArcade?.price !== undefined
    && String(selectedArcade.price).trim() !== ""
      ? String(selectedArcade.price).trim()
      : null;

  return {
    selectedArcade,
    selectedDetail,
    detailLoading,
    detailError,
    loadDetail,
    selectedEngine,
    selectedPoint,
    mapped: Boolean(selectedPoint),
    mapCenter,
    mapZoom,
    mapStatusText,
    positionHint,
    selectedRegionParts,
    selectedRegionLabel,
    selectedFallbackRegionName,
    actions,
    primaryNavAction,
    openingHours,
    commentMarkup,
    overviewTitles,
    totalMachines: getTotalMachineCount(selectedArcade),
    updatedDate: formatUpdatedDate(selectedArcade?.updated_at),
    sourceLabel: formatSourceLabel(selectedArcade?.source),
    externalUrl: getSafeExternalUrl(selectedDetail?.url),
    priceText,
    copiedField,
    setMapRuntime,
    handleMapStatusChange,
    handleBackToList,
    handleCopy,
    handleAskAgentRoute
  };
}
