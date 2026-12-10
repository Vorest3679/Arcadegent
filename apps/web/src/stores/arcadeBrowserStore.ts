import { create } from "zustand";
import { DEFAULT_COUNTRY_CODE, orderCountriesChinaFirst } from "../lib/arcade/regions";
import {
  clearRecentArcadeSearches,
  loadRecentArcadeSearches,
  removeRecentArcadeSearch,
  saveRecentArcadeSearch
} from "../lib/arcade/searchHistory";
import { loadCachedClientLocation } from "../lib/map/clientLocation";
import type {
  ArcadeDetail,
  ArcadeSortBy,
  ArcadeSummary,
  CountryItem,
  PagedArcades,
  RegionItem,
  SortOrder
} from "../types";

export const EMPTY_PAGED_ARCADES: PagedArcades = {
  items: [],
  page: 1,
  page_size: 20,
  total: 0,
  total_pages: 0
};

export type ArcadeFilterDraft = {
  shopName?: string;
  titleName?: string;
  countryCode?: string;
  provinceCode?: string;
  cityCode?: string;
  countyCode?: string;
  provinces?: RegionItem[];
  provincesCountryKey?: string;
  cities?: RegionItem[];
  citiesProvinceKey?: string;
  countryCities?: RegionItem[];
  countryCitiesKey?: string;
  counties?: RegionItem[];
  countiesCityKey?: string;
  hasArcadesOnly?: boolean;
  sortBy?: ArcadeSortBy;
  sortOrder?: SortOrder;
};

type ArcadeBrowserStore = {
  countries: CountryItem[];
  provinces: RegionItem[];
  provincesCountryKey: string;
  cities: RegionItem[];
  citiesProvinceKey: string;
  countryCities: RegionItem[];
  countryCitiesKey: string;
  counties: RegionItem[];
  countiesCityKey: string;
  shopName: string;
  titleName: string;
  countryCode: string;
  provinceCode: string;
  cityCode: string;
  countyCode: string;
  hasArcadesOnly: boolean;
  sortBy: ArcadeSortBy;
  sortOrder: SortOrder;
  recentSearches: string[];
  loading: boolean;
  hasLoaded: boolean;
  error: string;
  paged: PagedArcades;
  previewArcade: ArcadeSummary | null;
  detail: ArcadeDetail | null;
  clientLocation: ReturnType<typeof loadCachedClientLocation>;
  setCountries: (countries: CountryItem[]) => void;
  setProvinces: (provinces: RegionItem[], countryKey: string) => void;
  setCities: (cities: RegionItem[], provinceKey: string) => void;
  setCountryCities: (cities: RegionItem[], countryKey: string) => void;
  setCounties: (counties: RegionItem[], cityKey: string) => void;
  setShopName: (shopName: string) => void;
  setTitleName: (titleName: string) => void;
  setCountryCode: (countryCode: string) => void;
  setProvinceCode: (provinceCode: string) => void;
  setCityCode: (cityCode: string) => void;
  setCountyCode: (countyCode: string) => void;
  setHasArcadesOnly: (hasArcadesOnly: boolean) => void;
  setSortBy: (sortBy: ArcadeSortBy) => void;
  setSortOrder: (sortOrder: SortOrder) => void;
  applyFilterPatch: (patch: ArcadeFilterDraft) => void;
  recordRecentSearch: (query: string) => void;
  deleteRecentSearch: (query: string) => void;
  clearRecentSearches: () => void;
  resetFilters: () => void;
  setLoading: (loading: boolean) => void;
  setHasLoaded: (hasLoaded: boolean) => void;
  setError: (error: string) => void;
  setPaged: (paged: PagedArcades) => void;
  setPreviewArcade: (previewArcade: ArcadeSummary | null) => void;
  setDetail: (detail: ArcadeDetail | null) => void;
  setClientLocation: (clientLocation: ReturnType<typeof loadCachedClientLocation>) => void;
};

export const useArcadeBrowserStore = create<ArcadeBrowserStore>((set) => ({
  countries: [],
  provinces: [],
  provincesCountryKey: "",
  cities: [],
  citiesProvinceKey: "",
  countryCities: [],
  countryCitiesKey: "",
  counties: [],
  countiesCityKey: "",
  shopName: "",
  titleName: "",
  countryCode: DEFAULT_COUNTRY_CODE,
  provinceCode: "",
  cityCode: "",
  countyCode: "",
  hasArcadesOnly: true,
  sortBy: "default",
  sortOrder: "desc",
  recentSearches: loadRecentArcadeSearches(),
  loading: false,
  hasLoaded: false,
  error: "",
  paged: EMPTY_PAGED_ARCADES,
  previewArcade: null,
  detail: null,
  clientLocation: loadCachedClientLocation(),
  setCountries: (countries) => set({ countries: orderCountriesChinaFirst(countries) }),
  setProvinces: (provinces, provincesCountryKey) => set({ provinces, provincesCountryKey }),
  setCities: (cities, citiesProvinceKey) => set({ cities, citiesProvinceKey }),
  setCountryCities: (countryCities, countryCitiesKey) => set({ countryCities, countryCitiesKey }),
  setCounties: (counties, countiesCityKey) => set({ counties, countiesCityKey }),
  setShopName: (shopName) => set({ shopName }),
  setTitleName: (titleName) => set((state) => ({
    titleName,
    sortBy: !titleName && state.sortBy === "title_quantity" ? "default" : state.sortBy
  })),
  setCountryCode: (countryCode) => set((state) => {
    const normalized = countryCode.trim().toUpperCase();
    if (normalized === state.countryCode) {
      return state;
    }
    const targetProvKey = normalized || "CN";
    const keepProvinces = state.provincesCountryKey === targetProvKey;
    return {
      countryCode: normalized,
      provinceCode: "",
      cityCode: "",
      countyCode: "",
      provinces: keepProvinces ? state.provinces : [],
      provincesCountryKey: keepProvinces ? state.provincesCountryKey : "",
      cities: [],
      citiesProvinceKey: "",
      countryCities: normalized && state.countryCitiesKey === normalized ? state.countryCities : [],
      countryCitiesKey: normalized && state.countryCitiesKey === normalized ? state.countryCitiesKey : "",
      counties: [],
      countiesCityKey: ""
    };
  }),
  setProvinceCode: (provinceCode) => set((state) => {
    if (provinceCode === state.provinceCode) {
      return state;
    }
    return {
      provinceCode,
      cityCode: "",
      countyCode: "",
      cities: [],
      citiesProvinceKey: "",
      counties: [],
      countiesCityKey: ""
    };
  }),
  setCityCode: (cityCode) => set((state) => {
    if (cityCode === state.cityCode) {
      return state;
    }
    return {
      cityCode,
      countyCode: "",
      counties: [],
      countiesCityKey: ""
    };
  }),
  setCountyCode: (countyCode) => set({ countyCode }),
  setHasArcadesOnly: (hasArcadesOnly) => set({ hasArcadesOnly }),
  setSortBy: (sortBy) => set((state) => ({
    sortBy,
    sortOrder:
      sortBy === "distance"
        ? "asc"
        : state.sortBy === "distance"
          ? "desc"
          : state.sortOrder
  })),
  setSortOrder: (sortOrder) => set({ sortOrder }),
  applyFilterPatch: (patch) => set((state) => {
    const nextCountryCode = patch.countryCode !== undefined
      ? patch.countryCode.trim().toUpperCase()
      : state.countryCode;
    const countryChanged = nextCountryCode !== state.countryCode;
    const nextProvinceCode = patch.provinceCode !== undefined
      ? patch.provinceCode
      : countryChanged
        ? ""
        : state.provinceCode;
    const provinceChanged = nextProvinceCode !== state.provinceCode;
    const nextCityCode = patch.cityCode !== undefined
      ? patch.cityCode
      : countryChanged || provinceChanged
        ? ""
        : state.cityCode;
    const cityChanged = nextCityCode !== state.cityCode;
    const nextCountyCode = patch.countyCode !== undefined
      ? patch.countyCode
      : countryChanged || provinceChanged || cityChanged
        ? ""
        : state.countyCode;

    const targetProvKey = nextCountryCode || "CN";
    const keepProvinces = state.provincesCountryKey === targetProvKey;

    const nextTitleName = patch.titleName !== undefined ? patch.titleName : state.titleName;
    const clearedTitle = Boolean(state.titleName && !nextTitleName);
    const rawSortBy = patch.sortBy !== undefined ? patch.sortBy : state.sortBy;
    const nextSortBy = clearedTitle && rawSortBy === "title_quantity" ? "default" : rawSortBy;
    const nextSortOrder = patch.sortOrder !== undefined
      ? patch.sortOrder
      : nextSortBy === "distance" && state.sortBy !== "distance"
        ? "asc"
        : nextSortBy !== "distance" && state.sortBy === "distance"
          ? "desc"
          : state.sortOrder;

    return {
      shopName: patch.shopName !== undefined ? patch.shopName : state.shopName,
      titleName: nextTitleName,
      countryCode: nextCountryCode,
      provinceCode: nextProvinceCode,
      cityCode: nextCityCode,
      countyCode: nextCountyCode,
      provinces: patch.provinces !== undefined ? patch.provinces : keepProvinces ? state.provinces : [],
      provincesCountryKey: patch.provincesCountryKey !== undefined
        ? patch.provincesCountryKey
        : keepProvinces
          ? state.provincesCountryKey
          : "",
      cities: patch.cities !== undefined ? patch.cities : countryChanged || provinceChanged ? [] : state.cities,
      citiesProvinceKey: patch.citiesProvinceKey !== undefined
        ? patch.citiesProvinceKey
        : countryChanged || provinceChanged
          ? ""
          : state.citiesProvinceKey,
      countryCities: patch.countryCities !== undefined
        ? patch.countryCities
        : countryChanged
          ? []
          : state.countryCities,
      countryCitiesKey: patch.countryCitiesKey !== undefined
        ? patch.countryCitiesKey
        : countryChanged
          ? ""
          : state.countryCitiesKey,
      counties: patch.counties !== undefined
        ? patch.counties
        : countryChanged || provinceChanged || cityChanged
          ? []
          : state.counties,
      countiesCityKey: patch.countiesCityKey !== undefined
        ? patch.countiesCityKey
        : countryChanged || provinceChanged || cityChanged
          ? ""
          : state.countiesCityKey,
      hasArcadesOnly: patch.hasArcadesOnly !== undefined ? patch.hasArcadesOnly : state.hasArcadesOnly,
      sortBy: nextSortBy,
      sortOrder: nextSortOrder
    };
  }),
  recordRecentSearch: (query) => set({ recentSearches: saveRecentArcadeSearch(query) }),
  deleteRecentSearch: (query) => set({ recentSearches: removeRecentArcadeSearch(query) }),
  clearRecentSearches: () => set({ recentSearches: clearRecentArcadeSearches() }),
  resetFilters: () => set((state) => {
    const keepCnProvinces = state.provincesCountryKey === DEFAULT_COUNTRY_CODE;
    return {
      shopName: "",
      titleName: "",
      countryCode: DEFAULT_COUNTRY_CODE,
      provinceCode: "",
      cityCode: "",
      countyCode: "",
      provinces: keepCnProvinces ? state.provinces : [],
      provincesCountryKey: keepCnProvinces ? DEFAULT_COUNTRY_CODE : "",
      cities: [],
      citiesProvinceKey: "",
      countryCities: [],
      countryCitiesKey: "",
      counties: [],
      countiesCityKey: "",
      hasArcadesOnly: true,
      sortBy: "default",
      sortOrder: "desc"
    };
  }),
  setLoading: (loading) => set({ loading }),
  setHasLoaded: (hasLoaded) => set({ hasLoaded }),
  setError: (error) => set({ error }),
  setPaged: (paged) => set({ paged }),
  setPreviewArcade: (previewArcade) => set({ previewArcade }),
  setDetail: (detail) => set({ detail }),
  setClientLocation: (clientLocation) => set({ clientLocation })
}));
