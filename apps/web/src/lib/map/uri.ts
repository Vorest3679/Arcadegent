import type { GeoPoint } from "../../types";

type GlobalUriOptions = {
  destination: GeoPoint;
  destinationName?: string;
  origin?: GeoPoint | null;
  mode?: "walk" | "car" | "walking" | "driving" | string;
};

function formatCoordinate(value: number): string {
  const fixed = value.toFixed(6);
  return fixed.replace(/\.?0+$/, "");
}

function appleTravelFlag(mode?: string): "w" | "d" {
  const normalized = (mode || "").toLowerCase();
  return normalized === "driving" || normalized === "drive" || normalized === "car" ? "d" : "w";
}

function googleTravelMode(mode?: string): "walking" | "driving" {
  return appleTravelFlag(mode) === "d" ? "driving" : "walking";
}

export function buildGoogleMapsNavigationUri({
  destination,
  origin,
  mode
}: GlobalUriOptions): string {
  const url = new URL("https://www.google.com/maps/dir/");
  url.searchParams.set("api", "1");
  url.searchParams.set("destination", `${formatCoordinate(destination.lat)},${formatCoordinate(destination.lng)}`);
  url.searchParams.set("travelmode", googleTravelMode(mode));
  if (origin) {
    url.searchParams.set("origin", `${formatCoordinate(origin.lat)},${formatCoordinate(origin.lng)}`);
  }
  return url.toString();
}

export function buildGoogleMapsMarkerUri(point: GeoPoint): string {
  const url = new URL("https://www.google.com/maps/search/");
  url.searchParams.set("api", "1");
  url.searchParams.set("query", `${formatCoordinate(point.lat)},${formatCoordinate(point.lng)}`);
  return url.toString();
}

export function buildAppleMapsNavigationUri({
  destination,
  origin,
  mode
}: GlobalUriOptions): string {
  const url = new URL("https://maps.apple.com/");
  url.searchParams.set("daddr", `${formatCoordinate(destination.lat)},${formatCoordinate(destination.lng)}`);
  url.searchParams.set("dirflg", appleTravelFlag(mode));
  if (origin) {
    url.searchParams.set("saddr", `${formatCoordinate(origin.lat)},${formatCoordinate(origin.lng)}`);
  }
  return url.toString();
}

export function buildAppleMapsMarkerUri(point: GeoPoint, label?: string): string {
  const coordinate = `${formatCoordinate(point.lat)},${formatCoordinate(point.lng)}`;
  const url = new URL("https://maps.apple.com/");
  url.searchParams.set("q", label?.trim() || coordinate);
  url.searchParams.set("ll", coordinate);
  return url.toString();
}
