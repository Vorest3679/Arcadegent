import type { ChatMapArtifacts, MapEngine, RouteSummary } from "../../types";
import { arcadeMapEngine } from "./coords";
import { isInMainlandChina } from "./region";

export function routeMapEngine(route?: RouteSummary | null): MapEngine | null {
  if (!route) {
    return null;
  }
  if (route.provider === "amap") {
    return "amap";
  }
  if (route.provider === "tomtom" || route.provider === "geoapify" || route.provider === "google") {
    return "maplibre";
  }
  const point = route.destination ?? route.origin ?? route.polyline[0];
  if (point) {
    return isInMainlandChina(point.lng, point.lat) ? "amap" : "maplibre";
  }
  return null;
}

export function mapEngineForArtifacts(artifacts: ChatMapArtifacts): MapEngine {
  const routeEngine = routeMapEngine(artifacts.route);
  if (routeEngine) {
    return routeEngine;
  }
  if (artifacts.destination) {
    return arcadeMapEngine(artifacts.destination);
  }
  if (artifacts.shops.length) {
    const overseas = artifacts.shops.filter((shop) => arcadeMapEngine(shop) === "maplibre").length;
    return overseas * 2 >= artifacts.shops.length ? "maplibre" : "amap";
  }
  if (artifacts.client_location) {
    return isInMainlandChina(artifacts.client_location.lng, artifacts.client_location.lat) ? "amap" : "maplibre";
  }
  return "amap";
}
