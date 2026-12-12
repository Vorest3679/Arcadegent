// Coarse coordinate-system and map-engine region predicates.
// Used only as a fallback when country_code / province_code metadata is absent,
// and to guard GCJ-02 <-> WGS-84 conversions. Mirrors backend infra/maps/geo_region.py.

type Ring = ReadonlyArray<readonly [number, number]>;

const MAINLAND_ENVELOPE: Ring = [
  [135.2, 48.5], [133.5, 45.2], [131.3, 44.8], [131.0, 42.4], [129.6, 42.3],
  [128.0, 41.3], [126.1, 41.0], [124.4, 40.0], [124.2, 39.5], [122.9, 37.5],
  [123.2, 30.2], [121.6, 27.0], [120.2, 25.7], [119.95, 25.3], [119.2, 24.8],
  [118.7, 24.48], [118.2, 24.4], [117.5, 23.2],
  [115.0, 22.0], [113.5, 21.6], [111.5, 20.0], [111.3, 18.1], [108.4, 18.1],
  [108.0, 21.5], [106.7, 22.0], [105.5, 23.2], [102.2, 22.4], [101.2, 21.1],
  [99.9, 21.1], [98.7, 23.8], [97.4, 24.5], [98.5, 28.0], [95.5, 29.0],
  [91.5, 27.6], [88.8, 27.2], [88.0, 28.0], [85.0, 28.5], [81.0, 30.2],
  [78.8, 32.5], [78.0, 35.4], [75.0, 37.0], [73.4, 39.5], [75.5, 40.5],
  [80.0, 42.0], [80.0, 45.0], [83.0, 47.2], [87.5, 49.2], [90.5, 47.5],
  [91.0, 45.0], [96.0, 43.0], [101.5, 42.5], [104.5, 41.6], [110.5, 42.8],
  [112.0, 45.0], [116.0, 45.5], [115.5, 47.8], [116.5, 49.8], [120.5, 53.6],
  [126.5, 53.2], [130.5, 48.0]
];

const MAINLAND_BBOX = MAINLAND_ENVELOPE.reduce(
  (acc, [lng, lat]) => {
    acc[0] = Math.min(acc[0], lng);
    acc[1] = Math.min(acc[1], lat);
    acc[2] = Math.max(acc[2], lng);
    acc[3] = Math.max(acc[3], lat);
    return acc;
  },
  [Infinity, Infinity, -Infinity, -Infinity] as [number, number, number, number]
);

const HONG_KONG_RING: Ring = [
  [113.82, 22.14], [114.48, 22.14], [114.48, 22.46],
  [114.23, 22.548], [114.12, 22.525], [114.07, 22.515],
  [113.99, 22.47], [113.86, 22.42], [113.82, 22.3]
];

const MACAO_RING: Ring = [
  [113.526, 22.182], [113.548, 22.178], [113.548, 22.105],
  [113.6, 22.105], [113.6, 22.215], [113.526, 22.215]
];

// Tilted polygon for Taiwan main island (avoids encroaching on Fujian's
// Pingtan / Nanri islands) plus separate boxes for Penghu, Kinmen and Matsu.
const TAIWAN_MAIN_RING: Ring = [
  [120.0, 21.8], [122.2, 21.8], [122.2, 25.35],
  [121.3, 25.35], [120.75, 24.85], [119.95, 23.6], [119.95, 22.5]
];

const TAIWAN_OUTLYING_BOXES: ReadonlyArray<readonly [number, number, number, number]> = [
  [119.3, 23.18, 119.72, 23.8], // Penghu
  [118.21, 24.38, 118.49, 24.54], // Kinmen
  [119.9, 25.95, 120.55, 26.42] // Matsu
];

function pointInRing(lng: number, lat: number, ring: Ring): boolean {
  let inside = false;
  let previousLng = ring[ring.length - 1][0];
  let previousLat = ring[ring.length - 1][1];
  for (const [currentLng, currentLat] of ring) {
    const crossesLatitude = currentLat > lat !== previousLat > lat;
    if (crossesLatitude) {
      const boundaryLng =
        ((previousLng - currentLng) * (lat - currentLat)) / (previousLat - currentLat) + currentLng;
      if (lng < boundaryLng) {
        inside = !inside;
      }
    }
    previousLng = currentLng;
    previousLat = currentLat;
  }
  return inside;
}

function inTaiwanRegion(lng: number, lat: number): boolean {
  if (pointInRing(lng, lat, TAIWAN_MAIN_RING)) {
    return true;
  }
  return TAIWAN_OUTLYING_BOXES.some(
    ([minLng, minLat, maxLng, maxLat]) => lng >= minLng && lng <= maxLng && lat >= minLat && lat <= maxLat
  );
}

export function isInHongKongMacao(lng: number, lat: number): boolean {
  return pointInRing(lng, lat, HONG_KONG_RING) || pointInRing(lng, lat, MACAO_RING);
}

export function isInMainlandChina(lng: number, lat: number): boolean {
  if (
    lng < MAINLAND_BBOX[0] ||
    lng > MAINLAND_BBOX[2] ||
    lat < MAINLAND_BBOX[1] ||
    lat > MAINLAND_BBOX[3]
  ) {
    return false;
  }
  if (isInHongKongMacao(lng, lat) || inTaiwanRegion(lng, lat)) {
    return false;
  }
  return pointInRing(lng, lat, MAINLAND_ENVELOPE);
}

export function isInGcj02Region(lng: number, lat: number): boolean {
  return isInMainlandChina(lng, lat) || isInHongKongMacao(lng, lat);
}
