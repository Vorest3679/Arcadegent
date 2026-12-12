/* 
AmapMapCanvas 组件负责在 Web 端渲染高德地图，
并提供地图实例的回调接口，供父组件进行地图操作和交互。
组件会根据传入的中心点和缩放级别初始化地图，并在地图加载状态发生变化时通过回调通知父组件。
同时，组件会处理地图资源的加载和销毁，确保在组件卸载时正确释放资源，避免内存泄漏。
*/
import { useEffect, useRef, useState } from "react";
import type { AmapRuntime } from "../../lib/map/runtime";
import type { GeoPoint } from "../../types";
import { toLngLatTuple } from "../../lib/amap/coords";
import { isAmapConfigured, loadAmapSdk } from "../../lib/amap/loader";
import { toUserErrorText } from "../../lib/errorText";

type AmapMapCanvasProps = {
  center?: GeoPoint | null;
  zoom?: number;
  fallbackRegionName?: string | null;
  emptyMessage?: string;
  onRuntimeChange: (runtime: AmapRuntime | null) => void;
  onStatusChange?: (status: "idle" | "loading" | "ready" | "disabled" | "error", message?: string) => void;
  // false: a static thumbnail (no gestures, no controls).
  interactive?: boolean;
  className?: string;
};

export function AmapMapCanvas({
  center,
  zoom = 12,
  fallbackRegionName,
  emptyMessage = "暂无地图数据",
  onRuntimeChange,
  onStatusChange,
  interactive = true,
  className
}: AmapMapCanvasProps) {
  const amapContainerRef = useRef<HTMLDivElement | null>(null);
  const amapInstanceRef = useRef<AmapRuntime | null>(null);
  const centerRef = useRef(center);
  const fallbackRegionNameRef = useRef(fallbackRegionName);
  const zoomRef = useRef(zoom);
  const interactiveRef = useRef(interactive);
  // The placeholder label only covers the map until it is drawn.
  const [ready, setReady] = useState(false);

  function moveToFallbackRegion(regionName?: string | null): void {
    const trimmedRegionName = regionName?.trim();
    const map = amapInstanceRef.current?.map;
    if (!trimmedRegionName || !map) {
      return;
    }
    if (typeof map.setZoom === "function") {
      map.setZoom(zoomRef.current);
    }
    if (typeof map.setCity === "function") {
      map.setCity(trimmedRegionName, () => undefined);
    }
  }

  useEffect(() => {
    zoomRef.current = zoom;
    if (typeof amapInstanceRef.current?.map?.setZoom === "function") {
      amapInstanceRef.current.map.setZoom(zoom);
    }
  }, [zoom]);

  useEffect(() => {
    let disposed = false;

    async function boot() {
      const hasMock = typeof window !== "undefined" && Boolean(window.__ARCADEGENT_AMAP_MOCK__);
      if (!hasMock && !isAmapConfigured()) {
        onStatusChange?.("disabled", "未配置高德地图 Web JS Key；已保留列表和高德导航。");
        onRuntimeChange(null);
        return;
      }

      onStatusChange?.("loading");
      try {
        const AMap = await loadAmapSdk();
        if (disposed || !amapContainerRef.current || !AMap?.Map) {
          return;
        }
        const map = new AMap.Map(amapContainerRef.current, {
          zoom: zoomRef.current,
          center: toLngLatTuple(centerRef.current) ?? undefined,
          resizeEnable: true,
          ...(interactiveRef.current
            ? {}
            : { dragEnable: false, zoomEnable: false, doubleClickZoom: false, scrollWheel: false, keyboardEnable: false })
        });
        if (interactiveRef.current && AMap.Scale) {
          map.addControl(new AMap.Scale());
        }
        if (interactiveRef.current && AMap.ToolBar) {
          map.addControl(new AMap.ToolBar());
        }
        amapInstanceRef.current = { AMap, map };
        if (!centerRef.current) {
          moveToFallbackRegion(fallbackRegionNameRef.current);
        }
        onRuntimeChange(amapInstanceRef.current);
        setReady(true);
        onStatusChange?.("ready");
      } catch (error) {
        if (disposed) {
          return;
        }
        onRuntimeChange(null);
        onStatusChange?.("error", toUserErrorText(error, "地图加载失败，请稍后重试。"));
      }
    }

    void boot();

    return () => {
      disposed = true;
      const map = amapInstanceRef.current?.map;
      if (typeof map?.destroy === "function") {
        try {
          map.destroy();
        } catch {
          // AMap controls can throw while removing themselves during React remounts.
        }
      }
      amapInstanceRef.current = null;
      setReady(false);
      onRuntimeChange(null);
    };
  }, [onRuntimeChange, onStatusChange]);

  useEffect(() => {
    centerRef.current = center;
    const tuple = toLngLatTuple(center);
    if (!tuple) {
      moveToFallbackRegion(fallbackRegionNameRef.current);
      return;
    }
    if (!amapInstanceRef.current?.map?.setCenter) {
      return;
    }
    amapInstanceRef.current.map.setCenter(tuple);
  }, [center]);

  useEffect(() => {
    fallbackRegionNameRef.current = fallbackRegionName;
    if (!centerRef.current) {
      moveToFallbackRegion(fallbackRegionName);
    }
  }, [fallbackRegionName]);

  return (
    <div className={className ? `amap-canvas-shell ${className}` : "amap-canvas-shell"}>
      {/* AMap adds `amap-container` (position: relative) to the element it
          mounts into, which would cancel an absolute layout; size it inline
          inside an absolutely placed wrapper instead. */}
      <div className="amap-canvas">
        {/* AMap.Map attaches its canvas, panes, and overlays to this node. */}
        <div ref={amapContainerRef} style={{ width: "100%", height: "100%" }} data-testid="arcade-map-canvas" />
      </div>
      {ready ? null : <div className="amap-empty-copy">{emptyMessage}</div>}
    </div>
  );
}
