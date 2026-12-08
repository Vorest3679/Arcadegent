import { useEffect, useRef } from "react";
import type { RouteSummary } from "../../types";
import type { MapLibreRuntime } from "../../lib/map/runtime";
import { normalizeRouteForEngine } from "../../lib/map/coords";
import { createMapLibreRoutePinElement, type RoutePinKind } from "../../lib/map/markers";

type UseMapLibreRouteOverlayOptions = {
  runtime: MapLibreRuntime | null;
  route?: RouteSummary | null;
  enabled?: boolean;
};

const SOURCE_ID = "arcade-route";
const CASING_LAYER_ID = "arcade-route-casing";
const LAYER_ID = "arcade-route-line";

export function useMapLibreRouteOverlay({
  runtime,
  route,
  enabled = true
}: UseMapLibreRouteOverlayOptions): void {
  const markersRef = useRef<any[]>([]);

  useEffect(() => {
    if (!enabled) {
      return;
    }
    const map = runtime?.map;
    const maplibregl = runtime?.maplibregl;
    if (!map) {
      return;
    }

    const normalized = normalizeRouteForEngine(route, "maplibre");
    let cancelled = false;

    const cleanup = () => {
      markersRef.current.forEach((marker) => marker.remove?.());
      markersRef.current = [];
      try {
        if (map.getLayer?.(LAYER_ID)) {
          map.removeLayer(LAYER_ID);
        }
        if (map.getLayer?.(CASING_LAYER_ID)) {
          map.removeLayer(CASING_LAYER_ID);
        }
        if (map.getSource?.(SOURCE_ID)) {
          map.removeSource(SOURCE_ID);
        }
      } catch {
        // The style may already be gone during canvas disposal.
      }
    };

    const render = () => {
      if (cancelled) {
        return;
      }
      cleanup();
      const polyline = normalized?.polyline ?? [];
      const origin = normalized?.origin ?? null;
      const destination = normalized?.destination ?? null;
      let coordinates = polyline.map((point) => [point.lng, point.lat] as [number, number]);
      if (coordinates.length < 2 && origin && destination) {
        coordinates = [
          [origin.lng, origin.lat],
          [destination.lng, destination.lat]
        ];
      }
      if (coordinates.length >= 2) {
        try {
          map.addSource(SOURCE_ID, {
            type: "geojson",
            data: {
              type: "Feature",
              properties: {},
              geometry: { type: "LineString", coordinates }
            }
          });
          map.addLayer({
            id: CASING_LAYER_ID,
            type: "line",
            source: SOURCE_ID,
            layout: { "line-join": "round", "line-cap": "round" },
            paint: { "line-color": "#ffffff", "line-width": 9.5, "line-opacity": 0.94 }
          });
          map.addLayer({
            id: LAYER_ID,
            type: "line",
            source: SOURCE_ID,
            layout: { "line-join": "round", "line-cap": "round" },
            paint: { "line-color": "#14967f", "line-width": 5.5, "line-opacity": 0.96 }
          });
        } catch {
          // A style may reject the source while it is still settling.
        }
      }

      const endpoints: Array<{ point: typeof origin; kind: RoutePinKind; anchor: "center" | "bottom" }> = [
        { point: origin, kind: "origin", anchor: "center" },
        { point: destination, kind: "destination", anchor: "bottom" }
      ];
      if (maplibregl?.Marker) {
        markersRef.current = endpoints
          .filter((entry) => Boolean(entry.point))
          .map((entry) => {
            const element = createMapLibreRoutePinElement(entry.kind);
            return new maplibregl.Marker({ element, anchor: entry.anchor })
              .setLngLat([entry.point!.lng, entry.point!.lat])
              .addTo(map);
          });
      }

      const lngs: number[] = [];
      const lats: number[] = [];
      for (const point of [origin, destination, ...polyline]) {
        if (point) {
          lngs.push(point.lng);
          lats.push(point.lat);
        }
      }
      if (lngs.length >= 2 && typeof map.fitBounds === "function") {
        map.fitBounds(
          [
            [Math.min(...lngs), Math.min(...lats)],
            [Math.max(...lngs), Math.max(...lats)]
          ],
          { padding: { top: 64, right: 44, bottom: 44, left: 44 }, maxZoom: 15, duration: 0 }
        );
      }
    };

    if (typeof map.isStyleLoaded === "function" && !map.isStyleLoaded()) {
      const onStyleReady = () => {
        if (typeof map.off === "function") {
          map.off("load", onStyleReady);
          map.off("styledata", onStyleReady);
        }
        render();
      };
      if (typeof map.once === "function") {
        map.once("load", onStyleReady);
        map.once("styledata", onStyleReady);
      }
      return () => {
        cancelled = true;
        if (typeof map.off === "function") {
          map.off("load", onStyleReady);
          map.off("styledata", onStyleReady);
        }
        cleanup();
      };
    }

    render();
    return () => {
      cancelled = true;
      cleanup();
    };
  }, [enabled, route, runtime]);
}
