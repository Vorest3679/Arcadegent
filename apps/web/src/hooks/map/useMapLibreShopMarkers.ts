import { useEffect, useRef } from "react";
import type { ArcadeSummary, GeoPoint, MapEngine } from "../../types";
import type { MapLibreRuntime } from "../../lib/map/runtime";
import { getArcadePointForEngine } from "../../lib/map/coords";
import { shopIdOf } from "../../lib/shopId";

type UseMapLibreShopMarkersOptions = {
  runtime: MapLibreRuntime | null;
  engine: MapEngine;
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

function markerElement(shop: ArcadeSummary, selected: boolean): HTMLButtonElement {
  // Keep transforms off the root element because MapLibre positions markers
  // with inline ``transform: translate(...)`` on the root node.
  const wrapper = document.createElement("button");
  wrapper.type = "button";
  wrapper.className = "maplibre-shop-marker-wrap";
  wrapper.dataset.testid = `map-marker-${shopIdOf(shop) ?? "legacy"}`;
  wrapper.dataset.shopId = String(shopIdOf(shop) ?? "");
  wrapper.setAttribute("aria-label", shop.name);

  const pin = document.createElement("span");
  pin.className = `maplibre-shop-marker${selected ? " is-selected" : ""}`;
  wrapper.appendChild(pin);
  return wrapper;
}

export function useMapLibreShopMarkers({
  runtime,
  engine,
  shops,
  shop,
  point,
  selectedShopId,
  onSelectShop,
  enabled = true
}: UseMapLibreShopMarkersOptions): void {
  const markersRef = useRef<any[]>([]);
  const onSelectShopRef = useRef(onSelectShop);
  onSelectShopRef.current = onSelectShop;

  useEffect(() => {
    if (!enabled) {
      markersRef.current.forEach((marker) => marker.remove?.());
      markersRef.current = [];
      return;
    }
    const map = runtime?.map;
    const maplibregl = runtime?.maplibregl;
    if (!map || !maplibregl?.Marker) {
      return;
    }

    markersRef.current.forEach((marker) => marker.remove?.());
    markersRef.current = [];

    const source = shops?.length ? shops : shop ? [shop] : [];
    const entries: MarkerEntry[] = [];
    source.forEach((item) => {
      const itemPoint = shops?.length ? getArcadePointForEngine(item, engine) : point;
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
      const element = markerElement(entry.shop, entry.selected);
      element.addEventListener("click", (event) => {
        event.stopPropagation();
        onSelectShopRef.current?.(entry.shop);
      });
      const marker = new maplibregl.Marker({ element, anchor: "bottom" })
        .setLngLat([entry.point.lng, entry.point.lat])
        .addTo(map);
      return marker;
    });
    markersRef.current = markers;

    const selected = entries.find((entry) => entry.selected);
    if (selected) {
      if (typeof map.jumpTo === "function") {
        map.jumpTo({ center: [selected.point.lng, selected.point.lat] });
      } else if (typeof map.setCenter === "function") {
        map.setCenter([selected.point.lng, selected.point.lat]);
      }
    } else if (markers.length > 1 && typeof map.fitBounds === "function") {
      const lngs = entries.map((entry) => entry.point.lng);
      const lats = entries.map((entry) => entry.point.lat);
      map.fitBounds(
        [
          [Math.min(...lngs), Math.min(...lats)],
          [Math.max(...lngs), Math.max(...lats)]
        ],
        { padding: 40, maxZoom: 15 }
      );
    }

    return () => {
      markersRef.current.forEach((marker) => marker.remove?.());
      markersRef.current = [];
    };
  }, [enabled, engine, point, runtime, selectedShopId, shop, shops]);
}
