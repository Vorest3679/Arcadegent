import type {
  ArcadeDetail,
  ArcadeSortBy,
  CountryItem,
  PagedArcades,
  RegionItem,
  ReverseGeocodeRequest,
  ReverseGeocodeResponse,
  SortOrder
} from "../types";
import { buildUrl, fetchJson, postJson } from "./http";

export async function listArcades(params: {
  keyword?: string;
  shop_name?: string;
  title_name?: string;
  country_code?: string;
  province_code?: string;
  city_code?: string;
  county_code?: string;
  has_arcades?: boolean;
  sort_by?: ArcadeSortBy;
  sort_order?: SortOrder;
  sort_title_name?: string;
  origin_lng?: number;
  origin_lat?: number;
  origin_coord_system?: "wgs84" | "gcj02";
  page?: number;
  page_size?: number;
}): Promise<PagedArcades> {
  return fetchJson<PagedArcades>(buildUrl("/api/arcades", params));
}

const inFlightArcadeDetails = new Map<number, Promise<ArcadeDetail>>();

export async function getArcadeDetail(shopId: number): Promise<ArcadeDetail> {
  const existing = inFlightArcadeDetails.get(shopId);
  if (existing) {
    return existing;
  }
  const request = fetchJson<ArcadeDetail>(buildUrl(`/api/arcades/${encodeURIComponent(String(shopId))}`))
    .finally(() => {
      inFlightArcadeDetails.delete(shopId);
    });
  inFlightArcadeDetails.set(shopId, request);
  return request;
}

export async function listCountries(): Promise<CountryItem[]> {
  try {
    return await fetchJson<CountryItem[]>(buildUrl("/api/regions/countries"));
  } catch {
    return [{ code: "CN", name: "中国", name_en: "China", count: 0 }];
  }
}

export async function listProvinces(countryCode?: string): Promise<RegionItem[]> {
  const normalized = countryCode?.trim().toUpperCase();
  if (normalized && normalized !== "CN") {
    return fetchJson<RegionItem[]>(buildUrl("/api/regions/provinces", { country_code: normalized }));
  }
  return fetchJson<RegionItem[]>(buildUrl("/api/regions/provinces"));
}

export async function listCities(provinceCode: string): Promise<RegionItem[]> {
  return fetchJson<RegionItem[]>(buildUrl("/api/regions/cities", { province_code: provinceCode }));
}

export async function listCountryCities(countryCode: string): Promise<RegionItem[]> {
  const normalized = countryCode.trim().toUpperCase();
  if (!normalized) {
    return [];
  }
  try {
    return await fetchJson<RegionItem[]>(buildUrl("/api/regions/cities", { country_code: normalized }));
  } catch {
    return [];
  }
}

export async function listCounties(cityCode: string): Promise<RegionItem[]> {
  return fetchJson<RegionItem[]>(buildUrl("/api/regions/counties", { city_code: cityCode }));
}

export async function reverseGeocodeLocation(
  payload: ReverseGeocodeRequest
): Promise<ReverseGeocodeResponse> {
  return postJson<ReverseGeocodeResponse>("/api/location/reverse-geocode", payload);
}
