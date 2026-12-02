/*
Hook: 在高德地图上渲染机厅位置的标记，
可以为候选列表或当前选中的单个机厅生成 Marker 覆盖物，并添加到地图上。
会监听机厅列表、选中态、坐标和地图实例的变化，在数据更新时重新渲染标记，
并在卸载或不活跃时清除标记，确保地图上不会混入过期点位。
*/
import { useEffect, useRef } from "react";
import type { AmapRuntime } from "../../lib/map/runtime";
import type { ArcadeSummary, GeoPoint } from "../../types";
import { getArcadeGcjPoint, toLngLatTuple } from "../../lib/amap/coords";
import { shopIdOf } from "../../lib/shopId";

type UseAmapShopMarkersOptions = {
  runtime: AmapRuntime | null;
  shops?: ArcadeSummary[];
  shop?: ArcadeSummary | null;
  point?: GeoPoint | null;
  selectedShopId?: number | null;
  onSelectShop?: (shop: ArcadeSummary) => void;
  enabled?: boolean;
};

type MarkerEntry = {
  shop: ArcadeSummary;
  point: GeoPoint;
  selected: boolean;
};

function escapeHtml(value: string): string {
  return value
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function markerHtml(shop: ArcadeSummary, selected: boolean): string {
  const shopId = escapeHtml(String(shopIdOf(shop) ?? "legacy"));
  return `
    <button
      type="button"
      class="amap-shop-marker${selected ? " is-selected" : ""}"
      data-testid="map-marker-${shopId}"
      data-shop-id="${shopId}"
      aria-label="${escapeHtml(shop.name)}"
    ></button>
  `;
}

function attachMarker(map: any, marker: any): void {
  try {
    if (typeof marker?.setMap === "function") {
      marker.setMap(map);
      return;
    }
    if (typeof map?.add === "function") {
      map.add(marker);
    }
  } catch {
    // AMap may throw while the underlying map instance is being recreated.
  }
}

function detachMarkers(map: any, markers: any[]): void {
  markers.forEach((marker) => {
    try {
      if (typeof marker?.setMap === "function") {
        marker.setMap(null);
        return;
      }
      if (typeof map?.remove === "function") {
        map.remove(marker);
      }
    } catch {
      // Best-effort cleanup for SDK objects during React remounts.
    }
  });
}

export function useAmapShopMarkers({
  runtime,
  shops,
  shop,
  point,
  selectedShopId,
  onSelectShop,
  enabled = true
}: UseAmapShopMarkersOptions): void {
  const markersRef = useRef<any[]>([]);

  useEffect(() => {
    if (!enabled) {
      if (runtime?.map && markersRef.current.length) {
        detachMarkers(runtime.map, markersRef.current);
      }
      markersRef.current = [];
      return;
    }
    if (!runtime?.AMap || !runtime.map) {
      return;
    }

    if (markersRef.current.length) {
      detachMarkers(runtime.map, markersRef.current);
    }
    markersRef.current = [];

    const entries: MarkerEntry[] = [];
    const source = shops?.length ? shops : shop ? [shop] : [];
    source.forEach((item) => {
      const itemPoint = shops?.length ? getArcadeGcjPoint(item) : point;
      if (!itemPoint) {
        return;
      }
      entries.push({
        shop: item,
        point: itemPoint,
        selected: shopIdOf(item) === selectedShopId || (!shops?.length && shopIdOf(item) === shopIdOf(shop))
      });
    });

    if (!entries.length) {
      return;
    }

    const markers = entries.map((entry) => {
      const marker = new runtime.AMap.Marker({
        position: toLngLatTuple(entry.point),
        content: markerHtml(entry.shop, entry.selected),
        extData: { shop: entry.shop },
        anchor: "bottom-center",
        zIndex: entry.selected ? 120 : 100
      });
      if (typeof marker.on === "function") {
        marker.on("click", () => onSelectShop?.(entry.shop));
      }
      return marker;
    });

    markersRef.current = markers;
    markers.forEach((marker) => attachMarker(runtime.map, marker));

    const selectedEntry = entries.find((entry) => entry.selected);
    const selectedTuple = toLngLatTuple(selectedEntry?.point);
    if (selectedTuple && typeof runtime.map.setCenter === "function") {
      runtime.map.setCenter(selectedTuple);
    } else if (markers.length > 1 && typeof runtime.map.setFitView === "function") {
      runtime.map.setFitView(markers);
    }

    return () => {
      if (markersRef.current.length) {
        detachMarkers(runtime.map, markersRef.current);
      }
      markersRef.current = [];
    };
  }, [enabled, onSelectShop, point, runtime, selectedShopId, shop, shops]);
}
