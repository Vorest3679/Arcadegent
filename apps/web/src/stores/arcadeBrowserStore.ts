import { create } from "zustand";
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
  setTitleName: (titleName) => set({ titleName }),
  setProvinceCode: (provinceCode) => set({
    provinceCode,
    cityCode: "",
    countyCode: "",
    cities: [],
    counties: []
  }),
  setCityCode: (cityCode) => set({
    cityCode,
    countyCode: "",
    counties: []
  }),
  setCountyCode: (countyCode) => set({ countyCode }),
  setHasArcadesOnly: (hasArcadesOnly) => set({ hasArcadesOnly }),
  setSortBy: (sortBy) => set((state) => ({
    sortBy,
    sortOrder: sortBy === "distance" ? "asc" : state.sortOrder
  })),
  setSortOrder: (sortOrder) => set({ sortOrder }),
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
