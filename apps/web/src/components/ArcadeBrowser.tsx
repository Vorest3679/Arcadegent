import { type FormEvent, useCallback, useEffect, useMemo, useRef } from "react";
import {
  listArcades,
  listCities,
  listCounties,
  listCountries,
  listCountryCities,
  listProvinces
} from "../api/arcadeApi";
import { isOverseasCountry } from "../lib/arcade/regions";
import { warmupClientLocationCache } from "../lib/map/clientLocation";
import { toUserErrorText } from "../lib/errorText";
import { shopIdOf } from "../lib/arcade/shopId";
import { useAppStore } from "../stores/appStore";
import { type ArcadeFilterDraft, useArcadeBrowserStore } from "../stores/arcadeBrowserStore";
import type { ArcadeSummary } from "../types";
import { ArcadeSearchPanel } from "./arcade/ArcadeSearchPanel";

const PAGE_SIZE = 20;

export function ArcadeBrowser() {
  const countryCode = useArcadeBrowserStore((state) => state.countryCode);
  const provinceCode = useArcadeBrowserStore((state) => state.provinceCode);
  const cityCode = useArcadeBrowserStore((state) => state.cityCode);
  const paged = useArcadeBrowserStore((state) => state.paged);
  const scrollContainerRef = useRef<HTMLDivElement | null>(null);
  const searchRequestIdRef = useRef(0);

  useEffect(() => {
    if (useArcadeBrowserStore.getState().countries.length > 0) {
      return;
    }
    let cancelled = false;

    async function loadCountries() {
      const rows = await listCountries();
      if (!cancelled) {
        useArcadeBrowserStore.getState().setCountries(rows);
      }
    }

    void loadCountries();
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    const targetKey = countryCode || "CN";
    const store = useArcadeBrowserStore.getState();
    if (store.provincesCountryKey === targetKey && store.provinces.length > 0) {
      return;
    }
    let cancelled = false;

    async function loadProvincesForCountry() {
      try {
        const rows = await listProvinces(countryCode || undefined);
        const latestKey = useArcadeBrowserStore.getState().countryCode || "CN";
        if (!cancelled && latestKey === targetKey) {
          useArcadeBrowserStore.getState().setProvinces(rows, targetKey);
        }
      } catch {
        const latestKey = useArcadeBrowserStore.getState().countryCode || "CN";
        if (!cancelled && latestKey === targetKey) {
          useArcadeBrowserStore.getState().setProvinces([], "");
        }
      }
    }

    void loadProvincesForCountry();
    return () => {
      cancelled = true;
    };
  }, [countryCode]);

  useEffect(() => {
    if (!isOverseasCountry(countryCode)) {
      const store = useArcadeBrowserStore.getState();
      if (store.countryCities.length > 0 || store.countryCitiesKey) {
        store.setCountryCities([], "");
      }
      return;
    }
    const store = useArcadeBrowserStore.getState();
    if (store.countryCitiesKey === countryCode) {
      return;
    }
    let cancelled = false;

    async function loadCountryCitiesList() {
      try {
        const rows = await listCountryCities(countryCode);
        if (!cancelled && useArcadeBrowserStore.getState().countryCode === countryCode) {
          useArcadeBrowserStore.getState().setCountryCities(rows, countryCode);
        }
      } catch {
        if (!cancelled && useArcadeBrowserStore.getState().countryCode === countryCode) {
          useArcadeBrowserStore.getState().setCountryCities([], "");
        }
      }
    }

    void loadCountryCitiesList();
    return () => {
      cancelled = true;
    };
  }, [countryCode]);

  useEffect(() => {
    if (!provinceCode) {
      const store = useArcadeBrowserStore.getState();
      if (store.cities.length > 0) {
        store.setCities([], "");
      }
      if (!store.cityCode && store.counties.length > 0) {
        store.setCounties([], "");
      }
      return;
    }
    const store = useArcadeBrowserStore.getState();
    if (store.citiesProvinceKey === provinceCode && store.cities.length > 0) {
      return;
    }

    let cancelled = false;
    async function loadCities() {
      const rows = await listCities(provinceCode);
      if (!cancelled && useArcadeBrowserStore.getState().provinceCode === provinceCode) {
        useArcadeBrowserStore.getState().setCities(rows, provinceCode);
      }
    }

    void loadCities();
    return () => {
      cancelled = true;
    };
  }, [provinceCode]);

  useEffect(() => {
    if (!cityCode || isOverseasCountry(countryCode)) {
      if (useArcadeBrowserStore.getState().counties.length > 0) {
        useArcadeBrowserStore.getState().setCounties([], "");
      }
      return;
    }
    const store = useArcadeBrowserStore.getState();
    if (store.countiesCityKey === cityCode && store.counties.length > 0) {
      return;
    }

    let cancelled = false;
    async function loadCounties() {
      const rows = await listCounties(cityCode);
      if (!cancelled && useArcadeBrowserStore.getState().cityCode === cityCode) {
        useArcadeBrowserStore.getState().setCounties(rows, cityCode);
      }
    }

    void loadCounties();
    return () => {
      cancelled = true;
    };
  }, [cityCode, countryCode]);

  useEffect(() => {
    let cancelled = false;

    async function refreshClientLocation() {
      const location = await warmupClientLocationCache();
      if (!cancelled && location) {
        useArcadeBrowserStore.getState().setClientLocation(location);
      }
    }

    void refreshClientLocation();
    return () => {
      cancelled = true;
    };
  }, []);

  const runSearch = useCallback(async (page = 1, options?: { scrollToTop?: boolean }): Promise<void> => {
    const requestId = ++searchRequestIdRef.current;
    const state = useArcadeBrowserStore.getState();
    state.setLoading(true);
    state.setError("");

    try {
      let clientLocation = state.clientLocation;
      if (state.sortBy === "distance" && !clientLocation) {
        const refreshed = await warmupClientLocationCache();
        if (refreshed) {
          useArcadeBrowserStore.getState().setClientLocation(refreshed);
          clientLocation = refreshed;
        }
      }

      const latestInput = useArcadeBrowserStore.getState();
      const legacyKeyword = [latestInput.shopName.trim(), latestInput.titleName].filter(Boolean).join(" ");
      const payload = await listArcades({
        keyword: legacyKeyword,
        shop_name: latestInput.shopName.trim(),
        title_name: latestInput.titleName || undefined,
        country_code: latestInput.countryCode || undefined,
        province_code: latestInput.provinceCode || undefined,
        city_code: latestInput.cityCode || undefined,
        county_code: latestInput.countyCode || undefined,
        has_arcades: latestInput.hasArcadesOnly ? true : undefined,
        sort_by: latestInput.sortBy,
        sort_order: latestInput.sortOrder,
        sort_title_name: latestInput.sortBy === "title_quantity" ? latestInput.titleName || undefined : undefined,
        origin_lng: latestInput.sortBy === "distance" ? clientLocation?.lng : undefined,
        origin_lat: latestInput.sortBy === "distance" ? clientLocation?.lat : undefined,
        origin_coord_system: latestInput.sortBy === "distance" ? "wgs84" : undefined,
        page,
        page_size: PAGE_SIZE
      });
      if (requestId !== searchRequestIdRef.current) {
        return;
      }
      const latestStore = useArcadeBrowserStore.getState();
      latestStore.setPaged(payload);
      latestStore.setHasLoaded(true);
      if (options?.scrollToTop) {
        scrollContainerRef.current?.scrollTo({ top: 0, behavior: "smooth" });
      }
    } catch (err) {
      if (requestId !== searchRequestIdRef.current) {
        return;
      }
      useArcadeBrowserStore.getState().setError(toUserErrorText(err, "检索机厅失败，请稍后重试。"));
    } finally {
      if (requestId === searchRequestIdRef.current) {
        useArcadeBrowserStore.getState().setLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    if (!useArcadeBrowserStore.getState().hasLoaded) {
      void runSearch(1);
    }
  }, [runSearch]);

  const onSubmit = useCallback(async (event: FormEvent): Promise<void> => {
    event.preventDefault();
    const trimmed = useArcadeBrowserStore.getState().shopName.trim();
    if (trimmed) {
      useArcadeBrowserStore.getState().recordRecentSearch(trimmed);
    }
    await runSearch(1);
  }, [runSearch]);

  const onQuickSearch = useCallback(async (query: string): Promise<void> => {
    const store = useArcadeBrowserStore.getState();
    store.setShopName(query);
    if (query.trim()) {
      store.recordRecentSearch(query);
    }
    await runSearch(1);
  }, [runSearch]);

  const onApplyFilters = useCallback(async (patch: ArcadeFilterDraft): Promise<void> => {
    const store = useArcadeBrowserStore.getState();
    store.applyFilterPatch(patch);
    if (patch.shopName?.trim()) {
      store.recordRecentSearch(patch.shopName);
    }
    await runSearch(1);
  }, [runSearch]);

  const onReset = useCallback(async (): Promise<void> => {
    useArcadeBrowserStore.getState().resetFilters();
    await runSearch(1);
  }, [runSearch]);

  const onOpenShop = useCallback((item: ArcadeSummary) => {
    const itemId = shopIdOf(item);
    if (itemId === null) {
      return;
    }
    useArcadeBrowserStore.getState().setPreviewArcade(item);
    useAppStore.getState().openArcadeDetail(itemId);
  }, []);

  const pageHint = useMemo(() => {
    if (paged.total <= 0) {
      return "暂无结果";
    }
    const start = (paged.page - 1) * paged.page_size + 1;
    const end = Math.min(paged.total, paged.page * paged.page_size);
    return `${start}-${end} / ${paged.total}`;
  }, [paged]);

  return (
    <div ref={scrollContainerRef} className="min-h-0 min-w-0 flex-1 overflow-y-auto">
      <div className="mx-auto flex w-full min-w-0 max-w-6xl flex-col gap-5 p-4 pb-10 sm:p-6">
        <ArcadeSearchPanel
          pageHint={pageHint}
          onSubmit={onSubmit}
          onQuickSearch={onQuickSearch}
          onApplyFilters={onApplyFilters}
          onReset={onReset}
          onOpenShop={onOpenShop}
          onSearchPage={(page) => void runSearch(page, { scrollToTop: true })}
        />
      </div>
    </div>
  );
}
