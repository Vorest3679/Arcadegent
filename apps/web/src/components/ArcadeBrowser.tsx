import { FormEvent, useCallback, useEffect, useMemo } from "react";
import { listArcades, listCities, listCounties, listProvinces } from "../api/arcadeApi";
import { warmupClientLocationCache } from "../lib/clientLocation";
import { shopIdOf } from "../lib/shopId";
import { useAppStore } from "../stores/appStore";
import { useArcadeBrowserStore } from "../stores/arcadeBrowserStore";
import type { ArcadeSummary } from "../types";
import { ArcadeSearchPanel } from "./arcade/ArcadeSearchPanel";

const PAGE_SIZE = 20;

export function ArcadeBrowser() {
  const provinceCode = useArcadeBrowserStore((state) => state.provinceCode);
  const cityCode = useArcadeBrowserStore((state) => state.cityCode);
  const paged = useArcadeBrowserStore((state) => state.paged);

  useEffect(() => {
    if (useArcadeBrowserStore.getState().provinces.length > 0) {
      return;
    }
    let cancelled = false;

    async function loadProvinces() {
      const rows = await listProvinces();
      if (!cancelled) {
        useArcadeBrowserStore.getState().setProvinces(rows);
      }
    }

    void loadProvinces();
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (!provinceCode) {
      const store = useArcadeBrowserStore.getState();
      if (store.cities.length > 0) {
        store.setCities([]);
      }
      if (store.counties.length > 0) {
        store.setCounties([]);
      }
      return;
    }
    if (useArcadeBrowserStore.getState().cities.length > 0) {
      return;
    }

    let cancelled = false;
    async function loadCities() {
      const rows = await listCities(provinceCode);
      if (!cancelled) {
        useArcadeBrowserStore.getState().setCities(rows);
      }
    }

    void loadCities();
    return () => {
      cancelled = true;
    };
  }, [provinceCode]);

  useEffect(() => {
    if (!cityCode) {
      if (useArcadeBrowserStore.getState().counties.length > 0) {
        useArcadeBrowserStore.getState().setCounties([]);
      }
      return;
    }
    if (useArcadeBrowserStore.getState().counties.length > 0) {
      return;
    }

    let cancelled = false;
    async function loadCounties() {
      const rows = await listCounties(cityCode);
      if (!cancelled) {
        useArcadeBrowserStore.getState().setCounties(rows);
      }
    }

    void loadCounties();
    return () => {
      cancelled = true;
    };
  }, [cityCode]);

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

  const runSearch = useCallback(async (page = 1): Promise<void> => {
    const state = useArcadeBrowserStore.getState();
    state.setLoading(true);
    state.setError("");

    try {
      const legacyKeyword = [state.shopName, state.titleName].filter(Boolean).join(" ");
      const payload = await listArcades({
        keyword: legacyKeyword,
        shop_name: state.shopName,
        title_name: state.titleName || undefined,
        province_code: state.provinceCode || undefined,
        city_code: state.cityCode || undefined,
        county_code: state.countyCode || undefined,
        has_arcades: state.hasArcadesOnly ? true : undefined,
        sort_by: state.sortBy,
        sort_order: state.sortOrder,
        sort_title_name: state.sortBy === "title_quantity" ? state.titleName || undefined : undefined,
        origin_lng: state.sortBy === "distance" ? state.clientLocation?.lng : undefined,
        origin_lat: state.sortBy === "distance" ? state.clientLocation?.lat : undefined,
        origin_coord_system: state.sortBy === "distance" ? "wgs84" : undefined,
        page,
        page_size: PAGE_SIZE
      });
      const latestStore = useArcadeBrowserStore.getState();
      latestStore.setPaged(payload);
      latestStore.setHasLoaded(true);
    } catch (err) {
      useArcadeBrowserStore.getState().setError(err instanceof Error ? err.message : "检索机厅失败");
    } finally {
      useArcadeBrowserStore.getState().setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!useArcadeBrowserStore.getState().hasLoaded) {
      void runSearch(1);
    }
  }, [runSearch]);

  const onSubmit = useCallback(async (event: FormEvent): Promise<void> => {
    event.preventDefault();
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
    <div className="min-h-0 flex-1 overflow-y-auto">
      <div className="mx-auto flex w-full max-w-5xl flex-col gap-5 p-4 sm:p-6">
        <ArcadeSearchPanel
          pageHint={pageHint}
          onSubmit={onSubmit}
          onReset={onReset}
          onOpenShop={onOpenShop}
          onSearchPage={(page) => void runSearch(page)}
        />
      </div>
    </div>
  );
}
