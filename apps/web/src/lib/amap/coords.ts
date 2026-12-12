/*
AMap-specific coordinate helpers. General GCJ-02/WGS-84 conversions now live
in ``lib/map/coords.ts``; this module re-exports them so existing AMap imports
keep working.
*/
import type { ClientLocationContext, GeoPoint } from "../../types";
import {
  approximateWgs84ToGcj02,
  getArcadeGcjPoint,
  normalizePointToGcj02,
  normalizeRoutePolyline,
  normalizeRouteToGcj02,
  toLngLatTuple
} from "../map/coords";

export {
  approximateWgs84ToGcj02,
  getArcadeGcjPoint,
  normalizePointToGcj02,
  normalizeRoutePolyline,
  normalizeRouteToGcj02,
  toLngLatTuple
};

function parseAmapLngLat(raw: any): [number, number] | null {
  if (!raw) {
    return null;
  }
  if (typeof raw === "string") {
    const [rawLng, rawLat] = raw.split(",");
    const lng = Number(rawLng);
    const lat = Number(rawLat);
    if (Number.isFinite(lng) && Number.isFinite(lat)) {
      return [lng, lat];
    }
  }
  if (Array.isArray(raw) && raw.length >= 2) {
    const lng = Number(raw[0]);
    const lat = Number(raw[1]);
    if (Number.isFinite(lng) && Number.isFinite(lat)) {
      return [lng, lat];
    }
  }
  if (typeof raw.lng === "number" && typeof raw.lat === "number") {
    return [raw.lng, raw.lat];
  }
  if (typeof raw.getLng === "function" && typeof raw.getLat === "function") {
    const lng = Number(raw.getLng());
    const lat = Number(raw.getLat());
    if (Number.isFinite(lng) && Number.isFinite(lat)) {
      return [lng, lat];
    }
  }
  return null;
}

export async function convertClientLocationToGcj02(
  AMap: any,
  location: ClientLocationContext
): Promise<GeoPoint | null> {
  if (!AMap?.convertFrom) {
    return approximateWgs84ToGcj02(location);
  }

  return new Promise<GeoPoint | null>((resolve) => {
    try {
      AMap.convertFrom([location.lng, location.lat], "gps", (status: string, result: any) => {
        if (status !== "complete") {
          resolve(approximateWgs84ToGcj02(location));
          return;
        }
        const first = Array.isArray(result?.locations) ? result.locations[0] : null;
        const parsed = parseAmapLngLat(first);
        if (!parsed) {
          resolve(approximateWgs84ToGcj02(location));
          return;
        }
        resolve({
          lng: parsed[0],
          lat: parsed[1],
          coord_system: "gcj02",
          source: "client",
          precision: "approx"
        });
      });
    } catch {
      resolve(approximateWgs84ToGcj02(location));
    }
  });
}

export async function geocodeAddressToGcj02(
  AMap: any,
  address?: string | null,
  city?: string | null
): Promise<GeoPoint | null> {
  const trimmedAddress = address?.trim();
  if (!AMap?.Geocoder || !trimmedAddress) {
    return null;
  }

  return new Promise<GeoPoint | null>((resolve) => {
    try {
      const geocoder = new AMap.Geocoder({
        city: city?.trim() || undefined
      });
      geocoder.getLocation(trimmedAddress, (status: string, result: any) => {
        if (status !== "complete") {
          resolve(null);
          return;
        }
        const first = Array.isArray(result?.geocodes) ? result.geocodes[0] : null;
        const parsed = parseAmapLngLat(first?.location);
        if (!parsed) {
          resolve(null);
          return;
        }
        resolve({
          lng: parsed[0],
          lat: parsed[1],
          coord_system: "gcj02",
          source: "geocode",
          precision: "approx"
        });
      });
    } catch {
      resolve(null);
    }
  });
}
