/*
Hook: 在高德地图上渲染路线覆盖物，
根据传入的路线数据生成对应的 Polyline 覆盖物，并添加到地图上。
会监听路线数据和地图实例的变化，在数据更新时重新渲染覆盖物，
并在卸载或不活跃时清除覆盖物，确保地图上的显示与当前路线数据保持一致。
*/
import { useEffect, useRef } from "react";
import type { AmapRuntime } from "../../lib/map/runtime";
import { normalizePointToGcj02, normalizeRoutePolyline, toLngLatTuple } from "../../lib/amap/coords";
import { buildAmapRoutePinHtml, type RoutePinKind } from "../../lib/map/markers";
import type { RouteSummary } from "../../types";

type UseAmapRouteOverlayOptions = {
  runtime: AmapRuntime | null;
  route?: RouteSummary | null;
  enabled?: boolean;
};

function removeOverlays(map: any, overlays: any[]): void {
  if (!overlays.length || typeof map?.remove !== "function") {
    return;
  }
  try {
    map.remove(overlays);
  } catch {
    // The map canvas may already be disposing when React cleans up this overlay.
  }
}

export function useAmapRouteOverlay({
  runtime,
  route,
  enabled = true
}: UseAmapRouteOverlayOptions): void {
  const overlaysRef = useRef<any[]>([]);

  useEffect(() => {
    if (!enabled || !runtime?.AMap || !runtime.map) {
      return;
    }

    const path = normalizeRoutePolyline(route);
    removeOverlays(runtime.map, overlaysRef.current);
    overlaysRef.current = [];
    if (!path.length && !route?.origin && !route?.destination) {
      return;
    }

    const nextOverlays: any[] = [];
    if (path.length >= 2 && runtime.AMap.Polyline) {
      nextOverlays.push(
        new runtime.AMap.Polyline({
          path,
          strokeColor: "#14967f",
          strokeWeight: 6,
          strokeOpacity: 0.96,
          isOutline: true,
          outlineColor: "#ffffff",
          borderWeight: 2,
          showDir: true,
          lineJoin: "round",
          lineCap: "round",
          zIndex: 110
        })
      );
    }

    const origin = normalizePointToGcj02(route?.origin);
    const destination = normalizePointToGcj02(route?.destination);
    const endpoints: Array<{
      point: ReturnType<typeof normalizePointToGcj02>;
      kind: RoutePinKind;
      anchor: string;
      zIndex: number;
    }> = [
      { point: origin, kind: "origin", anchor: "center", zIndex: 140 },
      { point: destination, kind: "destination", anchor: "bottom-center", zIndex: 150 }
    ];
    if (runtime.AMap.Marker) {
      endpoints.forEach((entry) => {
        const tuple = toLngLatTuple(entry.point);
        if (!tuple) {
          return;
        }
        nextOverlays.push(
          new runtime.AMap.Marker({
            position: tuple,
            content: buildAmapRoutePinHtml(entry.kind),
            anchor: entry.anchor,
            zIndex: entry.zIndex
          })
        );
      });
    }

    overlaysRef.current = nextOverlays;
    if (typeof runtime.map.add === "function") {
      runtime.map.add(overlaysRef.current);
    }
    if (overlaysRef.current.length > 1 && typeof runtime.map.setFitView === "function") {
      runtime.map.setFitView(overlaysRef.current, false, [56, 40, 36, 40]);
    }

    return () => {
      removeOverlays(runtime.map, overlaysRef.current);
      overlaysRef.current = [];
    };
  }, [enabled, route, runtime]);
}
