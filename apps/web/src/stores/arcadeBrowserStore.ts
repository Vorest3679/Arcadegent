import { create } from "zustand";
import {
  clearRecentArcadeSearches,
  loadRecentArcadeSearches,
  removeRecentArcadeSearch,
  saveRecentArcadeSearch
} from "../lib/arcadeSearchHistory";
import { loadCachedClientLocation } from "../lib/clientLocation";
import type {
  ArcadeDetail,
  ArcadeSortBy,
  ArcadeSummary,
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
  provinceCode?: string;
  cityCode?: string;
  countyCode?: string;
  cities?: RegionItem[];
  counties?: RegionItem[];
  hasArcadesOnly?: boolean;
  sortBy?: ArcadeSortBy;
  sortOrder?: SortOrder;
};

type ArcadeBrowserStore = {
  provinces: RegionItem[];
  cities: RegionItem[];
  counties: RegionItem[];
  shopName: string;
  titleName: string;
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
  setProvinces: (provinces: RegionItem[]) => void;
  setCities: (cities: RegionItem[]) => void;
  setCounties: (counties: RegionItem[]) => void;
  setShopName: (shopName: string) => void;
  setTitleName: (titleName: string) => void;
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
  provinces: [],
  cities: [],
  counties: [],
  shopName: "",
  titleName: "",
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
  setProvinces: (provinces) => set({ provinces }),
  setCities: (cities) => set({ cities }),
  setCounties: (counties) => set({ counties }),
  setShopName: (shopName) => set({ shopName }),
  setTitleName: (titleName) => set((state) => ({
    titleName,
    sortBy: !titleName && state.sortBy === "title_quantity" ? "default" : state.sortBy
  })),
  setProvinceCode: (provinceCode) => set((state) => {
    if (provinceCode === state.provinceCode) {
      return state;
    }
    return {
      provinceCode,
      cityCode: "",
      countyCode: "",
      cities: [],
      counties: []
    };
  }),
  setCityCode: (cityCode) => set((state) => {
    if (cityCode === state.cityCode) {
      return state;
    }
    return {
      cityCode,
      countyCode: "",
      counties: []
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
    const nextProvinceCode = patch.provinceCode !== undefined ? patch.provinceCode : state.provinceCode;
    const provinceChanged = nextProvinceCode !== state.provinceCode;
    const nextCityCode = patch.cityCode !== undefined
      ? patch.cityCode
      : provinceChanged
        ? ""
        : state.cityCode;
    const cityChanged = nextCityCode !== state.cityCode;
    const nextCountyCode = patch.countyCode !== undefined
      ? patch.countyCode
      : provinceChanged || cityChanged
        ? ""
        : state.countyCode;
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
      provinceCode: nextProvinceCode,
      cityCode: nextCityCode,
      countyCode: nextCountyCode,
      cities: patch.cities !== undefined ? patch.cities : provinceChanged ? [] : state.cities,
      counties: patch.counties !== undefined ? patch.counties : provinceChanged || cityChanged ? [] : state.counties,
      hasArcadesOnly: patch.hasArcadesOnly !== undefined ? patch.hasArcadesOnly : state.hasArcadesOnly,
      sortBy: nextSortBy,
      sortOrder: nextSortOrder
    };
  }),
  recordRecentSearch: (query) => set({ recentSearches: saveRecentArcadeSearch(query) }),
  deleteRecentSearch: (query) => set({ recentSearches: removeRecentArcadeSearch(query) }),
  clearRecentSearches: () => set({ recentSearches: clearRecentArcadeSearches() }),
  resetFilters: () => set({
    shopName: "",
    titleName: "",
    provinceCode: "",
    cityCode: "",
    countyCode: "",
    cities: [],
    counties: [],
    hasArcadesOnly: true,
    sortBy: "default",
    sortOrder: "desc"
  }),
  setLoading: (loading) => set({ loading }),
  setHasLoaded: (hasLoaded) => set({ hasLoaded }),
  setError: (error) => set({ error }),
  setPaged: (paged) => set({ paged }),
  setPreviewArcade: (previewArcade) => set({ previewArcade }),
  setDetail: (detail) => set({ detail }),
  setClientLocation: (clientLocation) => set({ clientLocation })
}));
