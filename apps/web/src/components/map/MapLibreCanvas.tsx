/*
MapLibreCanvas renders the global WGS-84 map (OpenFreeMap style by default).
The SDK is loaded on demand so mainland-only sessions do not pay its bundle
cost. E2E tests can inject ``window.__ARCADEGENT_MAPLIBRE_MOCK__``.
*/
import { useEffect, useRef, useState } from "react";
import type { MapLibreRuntime } from "../../lib/map/runtime";
import type { GeoPoint } from "../../types";
import { toLngLatTuple } from "../../lib/map/coords";

export type MapLibreStatus = "idle" | "loading" | "ready" | "disabled" | "error";

type MapLibreCanvasProps = {
  center?: GeoPoint | null;
  zoom?: number;
  fallbackRegionName?: string | null;
  emptyMessage?: string;
  onRuntimeChange: (runtime: MapLibreRuntime | null) => void;
  onStatusChange?: (status: MapLibreStatus, message?: string) => void;
  interactive?: boolean;
  className?: string;
};

const DEFAULT_STYLE_URL = "https://tiles.openfreemap.org/styles/liberty";
const OPENFREEMAP_ORIGIN = "https://tiles.openfreemap.org";

export function globalMapStyleUrl(): string {
  return import.meta.env.VITE_GLOBAL_MAP_STYLE_URL?.trim() || DEFAULT_STYLE_URL;
}

function buildTransformRequest(styleUrl: string) {
  if (!styleUrl.startsWith("/map-tiles/") || typeof window === "undefined") {
    return undefined;
  }
  const proxyPrefix = `${window.location.origin}/map-tiles`;
  return (url: string) => {
    if (url.startsWith(`${OPENFREEMAP_ORIGIN}/`) || url === OPENFREEMAP_ORIGIN) {
      return { url: `${proxyPrefix}${url.slice(OPENFREEMAP_ORIGIN.length)}` };
    }
    return { url };
  };
}

export function MapLibreCanvas({
  center,
  zoom = 12,
  emptyMessage = "暂无地图数据",
  onRuntimeChange,
  onStatusChange,
  interactive = true,
  className
}: MapLibreCanvasProps) {
  const maplibreContainerRef = useRef<HTMLDivElement | null>(null);
  const maplibreInstanceRef = useRef<MapLibreRuntime | null>(null);
  const centerRef = useRef(center);
  const zoomRef = useRef(zoom);
  const interactiveRef = useRef(interactive);
  const loadedRef = useRef(false);
  const hadInitialCenterRef = useRef(Boolean(toLngLatTuple(center)));
  const lastCenterKeyRef = useRef<string | null>(null);
  const [ready, setReady] = useState(false);

  const centerLng = center?.lng ?? null;
  const centerLat = center?.lat ?? null;

  useEffect(() => {
    zoomRef.current = zoom;
    const map = maplibreInstanceRef.current?.map;
    if (map && hadInitialCenterRef.current && typeof map.setZoom === "function") {
      map.setZoom(zoom);
    }
  }, [zoom]);

  useEffect(() => {
    let disposed = false;
    loadedRef.current = false;

    async function boot() {
      onStatusChange?.("loading");
      try {
        const mock = typeof window !== "undefined" ? window.__ARCADEGENT_MAPLIBRE_MOCK__ : undefined;
        let maplibregl: any;
        if (mock) {
          maplibregl = mock;
        } else {
          const module = await import("maplibre-gl");
          await import("maplibre-gl/dist/maplibre-gl.css");
          maplibregl = (module as any).default ?? module;
        }
        if (disposed || !maplibreContainerRef.current || !maplibregl?.Map) {
          return;
        }
        const styleUrl = globalMapStyleUrl();
        const centerTuple = toLngLatTuple(centerRef.current);
        hadInitialCenterRef.current = Boolean(centerTuple);
        lastCenterKeyRef.current = centerTuple ? `${centerTuple[0]},${centerTuple[1]}` : null;
        const map = new maplibregl.Map({
          container: maplibreContainerRef.current,
          style: styleUrl,
          center: centerTuple ?? [0, 20],
          zoom: centerTuple ? zoomRef.current : 1,
          interactive: interactiveRef.current,
          attributionControl: { compact: true },
          transformRequest: buildTransformRequest(styleUrl)
        });
        maplibreInstanceRef.current = { maplibregl, map };
        const markReady = () => {
          if (disposed) {
            return;
          }
          loadedRef.current = true;
          setReady(true);
          onStatusChange?.("ready");
        };
        if (typeof map.on === "function") {
          map.on("load", markReady);
          map.on("error", () => {
            if (disposed || loadedRef.current) {
              // Ignore transient per-tile errors once the style has loaded.
              return;
            }
            onStatusChange?.("error", "全球地图样式加载失败；已保留列表和外跳导航。");
          });
        } else {
          markReady();
        }
        onRuntimeChange(maplibreInstanceRef.current);
      } catch {
        if (!disposed) {
          onRuntimeChange(null);
          onStatusChange?.("error", "全球地图组件加载失败；已保留列表和外跳导航。");
        }
      }
    }

    void boot();

    return () => {
      disposed = true;
      loadedRef.current = false;
      const map = maplibreInstanceRef.current?.map;
      if (map && typeof map.remove === "function") {
        try {
          map.remove();
        } catch {
          // MapLibre may throw while the container is being removed.
        }
      }
      maplibreInstanceRef.current = null;
      setReady(false);
      onRuntimeChange(null);
    };
  }, [onRuntimeChange, onStatusChange]);

  useEffect(() => {
    centerRef.current = center;
    if (centerLng === null || centerLat === null) {
      return;
    }
    const nextKey = `${centerLng},${centerLat}`;
    if (lastCenterKeyRef.current === nextKey) {
      return;
    }
    const map = maplibreInstanceRef.current?.map;
    if (!map) {
      return;
    }
    const tuple: [number, number] = [centerLng, centerLat];
    const needsInitialZoom = !hadInitialCenterRef.current;
    hadInitialCenterRef.current = true;
    lastCenterKeyRef.current = nextKey;
    if (typeof map.jumpTo === "function") {
      map.jumpTo(needsInitialZoom ? { center: tuple, zoom: zoomRef.current } : { center: tuple });
    } else if (typeof map.setCenter === "function") {
      map.setCenter(tuple);
      if (needsInitialZoom && typeof map.setZoom === "function") {
        map.setZoom(zoomRef.current);
      }
    }
  }, [center, centerLng, centerLat]);

  return (
    <div className={className ? `maplibre-canvas-shell ${className}` : "maplibre-canvas-shell"}>
      <div className="maplibre-canvas">
        {/* maplibregl.Map mounts its canvas and controls into this node. */}
        <div ref={maplibreContainerRef} style={{ width: "100%", height: "100%" }} data-testid="arcade-maplibre-canvas" />
      </div>
      {ready ? null : <div className="maplibre-empty-copy">{emptyMessage}</div>}
    </div>
  );
}
