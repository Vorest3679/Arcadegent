import { type FormEvent, type KeyboardEvent, useEffect, useId, useMemo, useState } from "react";
import {
  ArrowDownWideNarrow,
  ArrowUpNarrowWide,
  ChevronLeft,
  ChevronRight,
  Compass,
  SlidersHorizontal
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { CustomSelect, type SelectOptionItem } from "@/components/ui/select";
import { useMediaQuery } from "@/hooks/useMediaQuery";
import { buildPaginationRange, formatSortSummary } from "@/lib/arcadeBrowserUtils";
import { DEFAULT_COUNTRY_CODE, getCountryDisplayName } from "@/lib/arcadeRegions";
import { cn } from "@/lib/utils";
import { type ArcadeFilterDraft, useArcadeBrowserStore } from "@/stores/arcadeBrowserStore";
import type { ArcadeSortBy, ArcadeSummary, SortOrder } from "@/types";
import { ArcadeActiveFilters } from "./ArcadeActiveFilters";
import { ArcadeFilterSidebar } from "./ArcadeFilterSidebar";
import { ArcadeMobileFilterSheet } from "./ArcadeMobileFilterSheet";
import { ArcadeEmptyState, ArcadeResultCard, ArcadeResultSkeletonList } from "./ArcadeResultCard";
import { ArcadeSearchBar } from "./ArcadeSearchBar";
import { ArcadeTitleRail } from "./ArcadeTitleRail";

type ArcadeSearchPanelProps = {
  pageHint: string;
  onSubmit: (event: FormEvent) => Promise<void>;
  onQuickSearch: (query: string) => Promise<void>;
  onApplyFilters: (patch: ArcadeFilterDraft) => Promise<void>;
  onReset: () => Promise<void>;
  onOpenShop: (item: ArcadeSummary) => void;
  onSearchPage: (page: number) => void;
};

export function ArcadeSearchPanel({
  pageHint,
  onSubmit,
  onQuickSearch,
  onApplyFilters,
  onReset,
  onOpenShop,
  onSearchPage
}: ArcadeSearchPanelProps) {
  const wide = useMediaQuery("(min-width: 1024px)");
  const sortSelectId = useId();
  const [mobileFilterOpen, setMobileFilterOpen] = useState(false);

  const countries = useArcadeBrowserStore((state) => state.countries);
  const provinces = useArcadeBrowserStore((state) => state.provinces);
  const cities = useArcadeBrowserStore((state) => state.cities);
  const countryCities = useArcadeBrowserStore((state) => state.countryCities);
  const counties = useArcadeBrowserStore((state) => state.counties);
  const shopName = useArcadeBrowserStore((state) => state.shopName);
  const titleName = useArcadeBrowserStore((state) => state.titleName);
  const countryCode = useArcadeBrowserStore((state) => state.countryCode);
  const provinceCode = useArcadeBrowserStore((state) => state.provinceCode);
  const cityCode = useArcadeBrowserStore((state) => state.cityCode);
  const countyCode = useArcadeBrowserStore((state) => state.countyCode);
  const hasArcadesOnly = useArcadeBrowserStore((state) => state.hasArcadesOnly);
  const sortBy = useArcadeBrowserStore((state) => state.sortBy);
  const sortOrder = useArcadeBrowserStore((state) => state.sortOrder);
  const recentSearches = useArcadeBrowserStore((state) => state.recentSearches);
  const clientLocation = useArcadeBrowserStore((state) => state.clientLocation);
  const loading = useArcadeBrowserStore((state) => state.loading);
  const hasLoaded = useArcadeBrowserStore((state) => state.hasLoaded);
  const error = useArcadeBrowserStore((state) => state.error);
  const paged = useArcadeBrowserStore((state) => state.paged);

  const setShopName = useArcadeBrowserStore((state) => state.setShopName);
  const deleteRecentSearch = useArcadeBrowserStore((state) => state.deleteRecentSearch);
  const clearRecentSearches = useArcadeBrowserStore((state) => state.clearRecentSearches);

  const totalPages = Math.max(1, paged.total_pages);
  const [pageInput, setPageInput] = useState(String(paged.page));

  useEffect(() => {
    setPageInput(String(paged.page));
  }, [paged.page]);

  const countryLabel = useMemo(() => {
    if (countryCode === DEFAULT_COUNTRY_CODE) {
      return "";
    }
    if (!countryCode) {
      return "全球全部";
    }
    return getCountryDisplayName(countryCode, countries);
  }, [countries, countryCode]);

  const regionLabel = useMemo(() => {
    const parts: string[] = [];
    if (provinceCode) {
      parts.push(provinces.find((item) => item.code === provinceCode)?.name ?? provinceCode);
    }
    if (cityCode) {
      const cityMatch =
        cities.find((item) => item.code === cityCode)
        ?? countryCities.find((item) => item.code === cityCode);
      parts.push(cityMatch?.name ?? cityCode);
    }
    if (countyCode) {
      parts.push(counties.find((item) => item.code === countyCode)?.name ?? countyCode);
    }
    return parts.filter((part, idx, arr) => arr.indexOf(part) === idx).join(" / ");
  }, [provinces, cities, countryCities, counties, provinceCode, cityCode, countyCode]);

  const activeLocationSummary = useMemo(() => {
    const baseName = countryCode ? getCountryDisplayName(countryCode, countries) : "全球";
    const leafRegion = regionLabel ? regionLabel.split(" / ").pop() ?? "" : "";
    if (baseName && leafRegion) {
      return `${baseName} · ${leafRegion}`;
    }
    return baseName;
  }, [countries, countryCode, regionLabel]);

  const activeFacetCount = useMemo(() => {
    let count = 0;
    if (countryCode !== DEFAULT_COUNTRY_CODE || provinceCode || cityCode) count += 1;
    if (titleName) count += 1;
    if (!hasArcadesOnly) count += 1;
    return count;
  }, [countryCode, provinceCode, cityCode, titleName, hasArcadesOnly]);

  const hasCustomFilters = Boolean(
    shopName.trim()
    || titleName
    || countryCode !== DEFAULT_COUNTRY_CODE
    || provinceCode
    || cityCode
    || countyCode
    || !hasArcadesOnly
    || sortBy !== "default"
    || sortOrder !== "desc"
  );

  const paginationItems = useMemo(
    () => buildPaginationRange(paged.page, totalPages),
    [paged.page, totalPages]
  );

  const desktopSortOptions = useMemo<SelectOptionItem[]>(
    () => [
      { value: "default", label: "综合默认" },
      { value: "distance", label: "距离优先" },
      {
        value: "title_quantity",
        label: titleName ? `${titleName}机台数` : "指定游戏种类机台数"
      },
      { value: "arcade_count", label: "游戏种类数" },
      { value: "updated_at", label: "更新时间" }
    ],
    [titleName]
  );

  const mobileSortOptions = useMemo<SelectOptionItem[]>(
    () => [
      { value: "default", label: "综合默认" },
      { value: "distance", label: "距离优先" },
      { value: "arcade_count", label: "游戏种类数" },
      {
        value: "title_quantity",
        label: titleName ? `${titleName}机台数` : "指定游戏种类台数",
        disabled: !titleName
      },
      { value: "updated_at", label: "最近更新" }
    ],
    [titleName]
  );

  function submitPageInput(): void {
    const parsedPage = Number.parseInt(pageInput, 10);
    const nextPage = Number.isFinite(parsedPage)
      ? Math.min(Math.max(parsedPage, 1), totalPages)
      : paged.page;

    setPageInput(String(nextPage));
    if (nextPage !== paged.page && !loading) {
      onSearchPage(nextPage);
    }
  }

  function onPageInputKeyDown(event: KeyboardEvent<HTMLInputElement>): void {
    if (event.key === "Enter") {
      event.preventDefault();
      submitPageInput();
      event.currentTarget.blur();
    }
    if (event.key === "Escape") {
      setPageInput(String(paged.page));
      event.currentTarget.blur();
    }
  }

  function handleSortFieldChange(nextSort: ArcadeSortBy): void {
    const nextOrder: SortOrder = nextSort === "distance"
      ? "asc"
      : sortBy === "distance"
        ? "desc"
        : sortOrder;
    void onApplyFilters({ sortBy: nextSort, sortOrder: nextOrder });
  }

  function handleToggleSortOrder(): void {
    const nextOrder: SortOrder = sortOrder === "desc" ? "asc" : "desc";
    void onApplyFilters({ sortOrder: nextOrder });
  }

  function handleToggleNearby(): void {
    if (sortBy === "distance") {
      void onApplyFilters({ sortBy: "default", sortOrder: "desc" });
    } else {
      void onApplyFilters({ sortBy: "distance", sortOrder: "asc" });
    }
  }

  const sortSummary = sortBy !== "default" ? formatSortSummary(sortBy, sortOrder, titleName) : "";

  return (
    <div className="flex min-w-0 flex-col gap-4">
      <section className="grid min-w-0 gap-3">
        <div className="flex flex-col gap-1 sm:flex-row sm:items-end sm:justify-between">
          <div className="grid gap-0.5">
            <h2 className="text-lg font-bold tracking-tight text-foreground sm:text-xl">
              探索全球音游机厅
            </h2>
            <p className="text-xs text-muted-foreground sm:text-sm">
              支持全球 {countries.length > 1 ? `${countries.length} 个国家与地区` : "多地区"} 检索，按目的地、热门游戏种类或店名快速发现机厅。
            </p>
          </div>
          {hasLoaded ? (
            <span className="hidden text-xs font-medium text-muted-foreground lg:inline">
              共收录匹配结果 <b className="text-foreground">{paged.total}</b> 家
            </span>
          ) : null}
        </div>

        <ArcadeSearchBar
          value={shopName}
          loading={loading}
          recentSearches={recentSearches}
          activeTitleName={titleName}
          countries={countries}
          countryCode={countryCode}
          activeLocationSummary={activeLocationSummary}
          clientLocation={clientLocation}
          onChange={setShopName}
          onSubmit={onSubmit}
          onSelectRecent={(query) => void onQuickSearch(query)}
          onDeleteRecent={deleteRecentSearch}
          onClearRecent={clearRecentSearches}
          onSelectTitleSuggestion={(selected) => {
            void onApplyFilters({ titleName: selected, shopName: "" });
          }}
          onSelectDestination={(selection) => {
            void onApplyFilters({
              shopName: "",
              countryCode: selection.countryCode,
              provinceCode: selection.provinceCode ?? "",
              cityCode: selection.cityCode ?? "",
              countyCode: ""
            });
          }}
        />

        <ArcadeTitleRail
          selectedTitle={titleName}
          disabled={loading}
          onSelectTitle={(nextTitle) => void onApplyFilters({ titleName: nextTitle })}
        />
      </section>

      {!wide ? (
        <div className="flex items-center gap-2" data-testid="arcade-mobile-toolbar">
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => setMobileFilterOpen(true)}
            data-testid="arcade-mobile-filter-trigger"
            className="h-9 rounded-xl bg-card/95 px-3"
          >
            <SlidersHorizontal className="size-3.5 text-primary" aria-hidden="true" />
            <span>筛选</span>
            {activeFacetCount > 0 ? (
              <Badge variant="default" className="h-4.5 min-w-4.5 rounded-full px-1 text-[10px]">
                {activeFacetCount}
              </Badge>
            ) : null}
          </Button>

          <Button
            type="button"
            variant={sortBy === "distance" ? "default" : "outline"}
            size="sm"
            disabled={loading}
            onClick={handleToggleNearby}
            className={cn("h-9 rounded-xl px-3", sortBy !== "distance" && "bg-card/95")}
          >
            <Compass className="size-3.5" aria-hidden="true" />
            <span>离我最近</span>
          </Button>

          <div className="ml-auto flex min-w-0 items-center gap-1.5">
            <label htmlFor={sortSelectId} className="sr-only">排序字段</label>
            <CustomSelect
              id={sortSelectId}
              aria-label="排序字段"
              size="sm"
              value={sortBy}
              options={mobileSortOptions}
              onValueChange={(next) => handleSortFieldChange(next as ArcadeSortBy)}
              className="h-9 w-32 rounded-xl bg-card/95 text-xs"
              contentClassName="min-w-40"
            />
          </div>

          <ArcadeMobileFilterSheet
            open={mobileFilterOpen}
            onOpenChange={setMobileFilterOpen}
            countries={countries}
            initialProvinces={provinces}
            initialCities={cities}
            initialCountryCities={countryCities}
            initialCounties={counties}
            countryCode={countryCode}
            provinceCode={provinceCode}
            cityCode={cityCode}
            countyCode={countyCode}
            titleName={titleName}
            hasArcadesOnly={hasArcadesOnly}
            sortBy={sortBy}
            sortOrder={sortOrder}
            onApply={(patch) => void onApplyFilters(patch)}
            onReset={() => void onReset()}
          />
        </div>
      ) : null}

      <div className="flex flex-col gap-5 lg:flex-row lg:items-start">
        {wide ? (
          <ArcadeFilterSidebar
            countries={countries}
            provinces={provinces}
            cities={cities}
            countryCities={countryCities}
            counties={counties}
            countryCode={countryCode}
            provinceCode={provinceCode}
            cityCode={cityCode}
            countyCode={countyCode}
            titleName={titleName}
            hasArcadesOnly={hasArcadesOnly}
            activeFilterCount={activeFacetCount}
            loading={loading}
            onApplyPatch={(patch) => void onApplyFilters(patch)}
            onReset={() => void onReset()}
          />
        ) : null}

        <div className="min-w-0 flex-1 grid gap-3.5">
          <div className="flex flex-wrap items-center justify-between gap-2.5 rounded-2xl border bg-card/85 px-4 py-2.5 shadow-2xs">
            <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
              <span className="font-semibold text-foreground">检索结果</span>
              <span aria-hidden="true" className="text-border">|</span>
              <span data-testid="arcade-result-summary">
                {pageHint}
                {sortSummary ? ` · ${sortSummary}` : ""}
              </span>
            </div>

            {wide ? (
              <div className="flex items-center gap-2">
                <Button
                  type="button"
                  variant={sortBy === "distance" ? "default" : "outline"}
                  size="xs"
                  disabled={loading}
                  onClick={handleToggleNearby}
                  className={cn("h-8 rounded-lg px-2.5", sortBy !== "distance" && "bg-background/70")}
                >
                  <Compass className="size-3.5" aria-hidden="true" />
                  离我最近
                </Button>

                <div className="flex items-center gap-1.5">
                  <label htmlFor={sortSelectId} className="sr-only">排序字段</label>
                  <CustomSelect
                    id={sortSelectId}
                    aria-label="排序字段"
                    size="sm"
                    value={sortBy}
                    options={desktopSortOptions}
                    onValueChange={(next) => handleSortFieldChange(next as ArcadeSortBy)}
                    className="w-36 bg-background/70"
                    contentClassName="min-w-44"
                  />

                  {sortBy !== "default" ? (
                    <Button
                      type="button"
                      variant="outline"
                      size="xs"
                      disabled={loading}
                      onClick={handleToggleSortOrder}
                      aria-label={`排序方向：${sortOrder === "desc" ? "降序" : "升序"}，点击切换`}
                      title={sortOrder === "desc" ? "当前降序，点击切换升序" : "当前升序，点击切换降序"}
                      className="h-8 rounded-lg bg-background/70 px-2"
                    >
                      {sortOrder === "desc" ? (
                        <ArrowDownWideNarrow className="size-3.5 text-primary" aria-hidden="true" />
                      ) : (
                        <ArrowUpNarrowWide className="size-3.5 text-primary" aria-hidden="true" />
                      )}
                      <span>{sortOrder === "desc" ? "降序" : "升序"}</span>
                    </Button>
                  ) : null}
                </div>
              </div>
            ) : null}
          </div>

          <ArcadeActiveFilters
            shopName={shopName}
            titleName={titleName}
            countryLabel={countryLabel}
            regionLabel={regionLabel}
            hasArcadesOnly={hasArcadesOnly}
            sortBy={sortBy}
            sortOrder={sortOrder}
            disabled={loading}
            onRemoveShopName={() => void onApplyFilters({ shopName: "" })}
            onRemoveTitleName={() => void onApplyFilters({ titleName: "" })}
            onRemoveCountry={() => void onApplyFilters({ countryCode: DEFAULT_COUNTRY_CODE, provinceCode: "", cityCode: "", countyCode: "" })}
            onRemoveRegion={() => void onApplyFilters({ provinceCode: "", cityCode: "", countyCode: "" })}
            onRestoreHasArcadesOnly={() => void onApplyFilters({ hasArcadesOnly: true })}
            onResetSort={() => void onApplyFilters({ sortBy: "default", sortOrder: "desc" })}
            onResetAll={() => void onReset()}
          />

          {error ? (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-destructive/25 bg-destructive/10 px-4 py-3 text-sm text-destructive">
              <span>{error}</span>
              <Button
                type="button"
                variant="outline"
                size="xs"
                className="bg-card text-foreground"
                onClick={() => onSearchPage(paged.page)}
              >
                重试
              </Button>
            </div>
          ) : null}

          {loading && !hasLoaded ? <ArcadeResultSkeletonList count={5} /> : null}

          {!loading && hasLoaded && paged.items.length === 0 ? (
            <ArcadeEmptyState
              hasCustomFilters={hasCustomFilters}
              onReset={() => void onReset()}
              onSelectTitle={(selected) => void onApplyFilters({ titleName: selected, shopName: "", provinceCode: "" })}
            />
          ) : null}

          {paged.items.length > 0 ? (
            <ul
              className={cn("grid gap-3 transition-opacity", loading && "opacity-60")}
              data-testid="arcade-result-list"
            >
              {paged.items.map((item) => (
                <li key={item.id ?? item.source_id ?? item.name}>
                  <ArcadeResultCard
                    item={item}
                    countries={countries}
                    highlightedTitle={titleName}
                    onOpenShop={onOpenShop}
                  />
                </li>
              ))}
            </ul>
          ) : null}

          {hasLoaded && paged.total > 0 ? (
            <nav
              aria-label="分页导航"
              className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border bg-card/85 px-4 py-3 shadow-2xs"
            >
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={paged.page <= 1 || loading}
                onClick={() => onSearchPage(Math.max(1, paged.page - 1))}
                className="bg-card"
              >
                <ChevronLeft aria-hidden="true" />
                上一页
              </Button>

              <div className="flex flex-wrap items-center justify-center gap-1">
                <div className="hidden items-center gap-1 sm:flex">
                  {paginationItems.map((entry, idx) =>
                    entry === "ellipsis" ? (
                      <span key={`ellipsis-${idx}`} className="px-1.5 text-xs text-muted-foreground">
                        …
                      </span>
                    ) : (
                      <Button
                        key={entry}
                        type="button"
                        variant={entry === paged.page ? "default" : "ghost"}
                        size="icon-sm"
                        disabled={loading}
                        aria-current={entry === paged.page ? "page" : undefined}
                        onClick={() => entry !== paged.page && onSearchPage(entry)}
                        className="text-xs"
                      >
                        {entry}
                      </Button>
                    )
                  )}
                </div>

                <span className="flex items-center gap-1.5 pl-1 text-xs text-muted-foreground sm:ml-2 sm:border-l sm:pl-3">
                  第
                  <Input
                    aria-label="页码"
                    inputMode="numeric"
                    pattern="[0-9]*"
                    value={pageInput}
                    disabled={loading || paged.total_pages === 0}
                    onChange={(event) => setPageInput(event.target.value.replace(/\D/g, ""))}
                    onBlur={submitPageInput}
                    onKeyDown={onPageInputKeyDown}
                    className="h-7 w-12 bg-card px-1 text-center text-xs"
                  />
                  / {totalPages} 页
                </span>
              </div>

              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={paged.page >= paged.total_pages || loading || paged.total_pages === 0}
                onClick={() => onSearchPage(paged.page + 1)}
                className="bg-card"
              >
                下一页
                <ChevronRight aria-hidden="true" />
              </Button>
            </nav>
          ) : null}
        </div>
      </div>
    </div>
  );
}
