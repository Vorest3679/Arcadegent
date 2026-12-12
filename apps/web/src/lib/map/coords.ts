import type {
  ArcadeSummary,
  ClientLocationContext,
  GeoPoint,
  MapEngine,
  RouteSummary
} from "../../types";
import { isInGcj02Region, isInMainlandChina } from "./region";

const EARTH_A = 6378245.0;
const EARTH_EE = 0.006693421622965943;

function transformLat(lng: number, lat: number): number {
  let ret = -100.0 + 2.0 * lng + 3.0 * lat + 0.2 * lat * lat + 0.1 * lng * lat + 0.2 * Math.sqrt(Math.abs(lng));
  ret += ((20.0 * Math.sin(6.0 * lng * Math.PI) + 20.0 * Math.sin(2.0 * lng * Math.PI)) * 2.0) / 3.0;
  ret += ((20.0 * Math.sin(lat * Math.PI) + 40.0 * Math.sin((lat / 3.0) * Math.PI)) * 2.0) / 3.0;
  ret += ((160.0 * Math.sin((lat / 12.0) * Math.PI) + 320 * Math.sin((lat * Math.PI) / 30.0)) * 2.0) / 3.0;
  return ret;
}

function transformLng(lng: number, lat: number): number {
  let ret = 300.0 + lng + 2.0 * lat + 0.1 * lng * lng + 0.1 * lng * lat + 0.1 * Math.sqrt(Math.abs(lng));
  ret += ((20.0 * Math.sin(6.0 * lng * Math.PI) + 20.0 * Math.sin(2.0 * lng * Math.PI)) * 2.0) / 3.0;
  ret += ((20.0 * Math.sin(lng * Math.PI) + 40.0 * Math.sin((lng / 3.0) * Math.PI)) * 2.0) / 3.0;
  ret += ((150.0 * Math.sin((lng / 12.0) * Math.PI) + 300.0 * Math.sin((lng / 30.0) * Math.PI)) * 2.0) / 3.0;
  return ret;
}

function wgs84ToGcj02Raw(lng: number, lat: number): [number, number] {
  let dLat = transformLat(lng - 105.0, lat - 35.0);
  let dLng = transformLng(lng - 105.0, lat - 35.0);
  const radLat = (lat / 180.0) * Math.PI;
  let magic = Math.sin(radLat);
  magic = 1 - EARTH_EE * magic * magic;
  const sqrtMagic = Math.sqrt(magic);
  dLat = (dLat * 180.0) / (((EARTH_A * (1 - EARTH_EE)) / (magic * sqrtMagic)) * Math.PI);
  dLng = (dLng * 180.0) / ((EARTH_A / sqrtMagic) * Math.cos(radLat) * Math.PI);
  return [lng + dLng, lat + dLat];
}

export function approximateWgs84ToGcj02(
  location: Pick<ClientLocationContext, "lng" | "lat">
): GeoPoint {
  const lng = location.lng;
  const lat = location.lat;
  if (!isInMainlandChina(lng, lat)) {
    return {
      lng,
      lat,
      coord_system: "gcj02",
      source: "client",
      precision: "approx"
    };
  }
  const [convertedLng, convertedLat] = wgs84ToGcj02Raw(lng, lat);
  return {
    lng: convertedLng,
    lat: convertedLat,
    coord_system: "gcj02",
    source: "client",
    precision: "approx"
  };
}

export function gcj02ToWgs84(point: GeoPoint): GeoPoint {
  if (point.coord_system !== "gcj02") {
    return point;
  }
  if (!isInGcj02Region(point.lng, point.lat)) {
    return { ...point, coord_system: "wgs84" };
  }
  let guessLng = point.lng;
  let guessLat = point.lat;
  for (let index = 0; index < 3; index += 1) {
    const [convertedLng, convertedLat] = wgs84ToGcj02Raw(guessLng, guessLat);
    guessLng -= convertedLng - point.lng;
    guessLat -= convertedLat - point.lat;
  }
  return {
    ...point,
    lng: guessLng,
    lat: guessLat,
    coord_system: "wgs84"
  };
}

export function toLngLatTuple(point?: Pick<GeoPoint, "lng" | "lat"> | null): [number, number] | null {
  if (!point) {
    return null;
  }
  return [point.lng, point.lat];
}

export function normalizePointToGcj02(point?: GeoPoint | null): GeoPoint | null {
  if (!point) {
    return null;
  }
  if (point.coord_system === "gcj02") {
    return point;
  }
  const converted = approximateWgs84ToGcj02(point);
  return {
    ...converted,
    source: point.source,
    precision: point.precision
  };
}

export function normalizePointForEngine(point: GeoPoint | null | undefined, engine: MapEngine): GeoPoint | null {
  if (!point) {
    return null;
  }
  if (engine === "amap") {
    return normalizePointToGcj02(point);
  }
  return gcj02ToWgs84(point);
}

export function normalizeRoutePolyline(route?: RouteSummary | null): Array<[number, number]> {
  const polyline = route?.polyline ?? [];
  if (!polyline.length) {
    return [];
  }
  return polyline
    .map((point) => normalizePointToGcj02(point))
    .filter((point): point is GeoPoint => Boolean(point))
    .map((point) => [point.lng, point.lat] as [number, number]);
}

export function normalizeRouteToGcj02(route?: RouteSummary | null): RouteSummary | null {
  if (!route) {
    return null;
  }
  const origin = normalizePointToGcj02(route.origin);
  const destination = normalizePointToGcj02(route.destination);
  const normalizedPolyline = route.polyline
    .map((point) => normalizePointToGcj02(point))
    .filter((point): point is GeoPoint => Boolean(point));

  return {
    ...route,
    origin,
    destination,
    polyline: normalizedPolyline
  };
}

export function normalizeRouteForEngine(
  route: RouteSummary | null | undefined,
  engine: MapEngine
): RouteSummary | null {
  if (!route) {
    return null;
  }
  const origin = normalizePointForEngine(route.origin, engine);
  const destination = normalizePointForEngine(route.destination, engine);
  const polyline = route.polyline
    .map((point) => normalizePointForEngine(point, engine))
    .filter((point): point is GeoPoint => Boolean(point));
  return {
    ...route,
    origin,
    destination,
    polyline
  };
}

export function getArcadeGcjPoint(value?: { geo?: { gcj02?: GeoPoint | null } | null } | null): GeoPoint | null {
  const point = value?.geo?.gcj02 ?? null;
  if (!point || point.coord_system !== "gcj02") {
    return null;
  }
  return point;
}

export function getArcadeWgsPoint(value?: { geo?: { wgs84?: GeoPoint | null } | null } | null): GeoPoint | null {
  const point = value?.geo?.wgs84 ?? null;
  if (!point || point.coord_system !== "wgs84") {
    return null;
  }
  return point;
}

export function getArcadeAnyPoint(
  value?: { geo?: { gcj02?: GeoPoint | null; wgs84?: GeoPoint | null } | null } | null
): GeoPoint | null {
  return getArcadeWgsPoint(value) ?? getArcadeGcjPoint(value);
}

export function arcadeMapEngine(shop?: ArcadeSummary | null): MapEngine {
  if (!shop) {
    return "amap";
  }
  const country = (shop.country_code || "").trim().toUpperCase();
  if (country && country !== "CN") {
    return "maplibre";
  }
  const provinceCode = (shop.province_code || "").trim();
  const provincePrefix = provinceCode.slice(0, 2);
  // Mirror backend _is_mainland_row: check HK/MO/TW prefixes even when legacy
  // rows omit country_code.
  if (["71", "81", "82"].includes(provincePrefix)) {
    return "maplibre";
  }
  if ((country === "CN" && provinceCode) || (!country && /^\d{12}$/.test(provinceCode))) {
    return "amap";
  }
  const point = getArcadeAnyPoint(shop);
  if (point) {
    return isInMainlandChina(point.lng, point.lat) ? "amap" : "maplibre";
  }
  return "amap";
}

export function getArcadePointForEngine(shop: ArcadeSummary | null | undefined, engine: MapEngine): GeoPoint | null {
  if (!shop) {
    return null;
  }
  if (engine === "amap") {
    const gcj = getArcadeGcjPoint(shop);
    if (gcj) {
      return gcj;
    }
    const wgs = getArcadeWgsPoint(shop);
    return wgs && isInMainlandChina(wgs.lng, wgs.lat) ? approximateWgs84ToGcj02(wgs) : null;
  }
  const wgs = getArcadeWgsPoint(shop);
  if (wgs) {
    return wgs;
  }
  const gcj = getArcadeGcjPoint(shop);
  return gcj ? gcj02ToWgs84(gcj) : null;
}
