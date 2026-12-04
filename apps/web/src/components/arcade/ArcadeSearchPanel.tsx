import { useEffect, useId, useState, type FormEvent, type KeyboardEvent, type ReactNode } from "react";
import { ChevronLeft, ChevronRight, Loader2, MapPin, RotateCcw, Search } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { cn } from "@/lib/utils";
import { getArcadeAnyPoint } from "../../lib/map/coords";
import { shopIdOf } from "../../lib/shopId";
import { arcadeDetailPath, isPlainLeftClick } from "../../lib/viewMode";
import { useArcadeBrowserStore } from "../../stores/arcadeBrowserStore";
import type { ArcadeSortBy, ArcadeSummary, SortOrder } from "../../types";
import { ArcadeTitleStrip } from "./ArcadeTitleIcon";
import { ARCADE_TITLE_OPTIONS } from "./titleOptions";

function Field({ label, children }: { label: string; children: (id: string) => ReactNode }) {
  const id = useId();
  return (
    <div className="grid gap-1.5">
      <Label htmlFor={id} className="text-xs text-muted-foreground">{label}</Label>
      {children(id)}
    </div>
  );
}

type ArcadeSearchPanelProps = {
  pageHint: string;
  onSubmit: (event: FormEvent) => Promise<void>;
  onReset: () => Promise<void>;
  onOpenShop: (item: ArcadeSummary) => void;
  onSearchPage: (page: number) => void;
};

export function ArcadeSearchPanel({
  pageHint,
  onSubmit,
  onReset,
  onOpenShop,
  onSearchPage
}: ArcadeSearchPanelProps) {
  const provinces = useArcadeBrowserStore((state) => state.provinces);
  const cities = useArcadeBrowserStore((state) => state.cities);
  const counties = useArcadeBrowserStore((state) => state.counties);
  const shopName = useArcadeBrowserStore((state) => state.shopName);
  const titleName = useArcadeBrowserStore((state) => state.titleName);
  const provinceCode = useArcadeBrowserStore((state) => state.provinceCode);
  const cityCode = useArcadeBrowserStore((state) => state.cityCode);
  const countyCode = useArcadeBrowserStore((state) => state.countyCode);
  const hasArcadesOnly = useArcadeBrowserStore((state) => state.hasArcadesOnly);
  const sortBy = useArcadeBrowserStore((state) => state.sortBy);
  const sortOrder = useArcadeBrowserStore((state) => state.sortOrder);
  const loading = useArcadeBrowserStore((state) => state.loading);
  const hasLoaded = useArcadeBrowserStore((state) => state.hasLoaded);
  const error = useArcadeBrowserStore((state) => state.error);
  const paged = useArcadeBrowserStore((state) => state.paged);
  const setShopName = useArcadeBrowserStore((state) => state.setShopName);
  const setTitleName = useArcadeBrowserStore((state) => state.setTitleName);
  const setProvinceCode = useArcadeBrowserStore((state) => state.setProvinceCode);
  const setCityCode = useArcadeBrowserStore((state) => state.setCityCode);
  const setCountyCode = useArcadeBrowserStore((state) => state.setCountyCode);
  const setHasArcadesOnly = useArcadeBrowserStore((state) => state.setHasArcadesOnly);
  const setSortBy = useArcadeBrowserStore((state) => state.setSortBy);
  const setSortOrder = useArcadeBrowserStore((state) => state.setSortOrder);
  const totalPages = Math.max(1, paged.total_pages);
  const [pageInput, setPageInput] = useState(String(paged.page));
  const sortHint =
    sortBy === "title_quantity" && titleName
      ? ` | ${titleName} ${sortOrder.toUpperCase()}`
      : "";
  const hasCustomFilters = Boolean(
    shopName.trim()
    || titleName
    || provinceCode
    || cityCode
    || countyCode
    || !hasArcadesOnly
    || sortBy !== "default"
    || sortOrder !== "desc"
  );

  useEffect(() => {
    setPageInput(String(paged.page));
  }, [paged.page]);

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

  const regionSelect = (
    id: string,
    value: string,
    onChange: (value: string) => void,
    rows: { code: string; name: string }[],
    disabled = false
  ) => (
    <NativeSelect id={id} value={value} onChange={(e) => onChange(e.target.value)} disabled={disabled} className="bg-card">
      <NativeSelectOption value="">全部</NativeSelectOption>
      {rows.map((row) => (
        <NativeSelectOption value={row.code} key={row.code}>
          {row.name}
        </NativeSelectOption>
      ))}
    </NativeSelect>
  );

  return (
    <>
      <Card className="gap-4 p-4 sm:p-5">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h2 className="text-sm font-semibold">筛选条件</h2>
          <p className="text-xs text-muted-foreground">按名称、机种、地区与排序筛选机厅，点击条目查看地图与机台详情。</p>
        </div>

        <form onSubmit={(event) => void onSubmit(event)} className="grid gap-3.5 md:grid-cols-12">
          <div className="md:order-1 md:col-span-5">
            <Field label="机厅名称">
              {(id) => (
                <Input
                  id={id}
                  value={shopName}
                  onChange={(e) => setShopName(e.target.value)}
                  placeholder="星际传奇"
                  className="bg-card"
                />
              )}
            </Field>
          </div>
          <div className="md:order-2 md:col-span-4">
            <Field label="机种">
              {(id) => (
                <NativeSelect
                  id={id}
                  data-testid="arcade-title-filter"
                  value={titleName}
                  onChange={(e) => setTitleName(e.target.value)}
                  className="bg-card"
                >
                  <NativeSelectOption value="">全部</NativeSelectOption>
                  {ARCADE_TITLE_OPTIONS.map((title) => (
                    <NativeSelectOption value={title} key={title}>
                      {title}
                    </NativeSelectOption>
                  ))}
                </NativeSelect>
              )}
            </Field>
          </div>

          <div className="grid grid-cols-2 gap-3 border-t pt-3.5 sm:grid-cols-3 md:order-4 md:col-span-12 xl:grid-cols-6">
            <Field label="省份">{(id) => regionSelect(id, provinceCode, setProvinceCode, provinces)}</Field>
            <Field label="城市">{(id) => regionSelect(id, cityCode, setCityCode, cities, !provinceCode)}</Field>
            <Field label="区县">{(id) => regionSelect(id, countyCode, setCountyCode, counties, !cityCode)}</Field>
            <Field label="排序字段">
              {(id) => (
                <NativeSelect id={id} value={sortBy} onChange={(e) => setSortBy(e.target.value as ArcadeSortBy)} className="bg-card">
                  <NativeSelectOption value="default">默认</NativeSelectOption>
                  <NativeSelectOption value="distance">距离</NativeSelectOption>
                  <NativeSelectOption value="title_quantity">指定机种机台数</NativeSelectOption>
                  <NativeSelectOption value="arcade_count">机种数</NativeSelectOption>
                  <NativeSelectOption value="updated_at">更新时间</NativeSelectOption>
                  <NativeSelectOption value="id">编号</NativeSelectOption>
                </NativeSelect>
              )}
            </Field>
            <Field label="排序方向">
              {(id) => (
                <NativeSelect id={id} value={sortOrder} onChange={(e) => setSortOrder(e.target.value as SortOrder)} className="bg-card">
                  <NativeSelectOption value="desc">降序</NativeSelectOption>
                  <NativeSelectOption value="asc">升序</NativeSelectOption>
                </NativeSelect>
              )}
            </Field>
            <div className="flex h-9 items-center gap-2 self-end">
              <Checkbox
                id="arcade-has-arcades"
                checked={hasArcadesOnly}
                onCheckedChange={(checked) => setHasArcadesOnly(checked === true)}
              />
              <Label htmlFor="arcade-has-arcades" className="cursor-pointer font-normal">仅看有机台</Label>
            </div>
          </div>

          <div className="flex items-end gap-2 md:order-3 md:col-span-3">
            <Button type="submit" disabled={loading} className="flex-1">
              {loading ? <Loader2 className="animate-spin" aria-hidden="true" /> : <Search aria-hidden="true" />}
              {loading ? "检索中..." : "检索"}
            </Button>
            <Button
              type="button"
              variant="outline"
              size="icon"
              disabled={loading || !hasCustomFilters}
              onClick={() => void onReset()}
              aria-label="重置筛选条件"
              title="重置筛选条件"
              className="shrink-0 bg-card"
            >
              <RotateCcw aria-hidden="true" />
            </Button>
          </div>
        </form>
      </Card>

      <Card className="gap-4 p-4 sm:p-5">
        <div className="flex flex-wrap items-baseline justify-between gap-2 border-b pb-3">
          <h2 className="text-sm font-semibold">检索结果</h2>
          <span className="text-xs text-muted-foreground">
            {pageHint}
            {sortHint}
          </span>
        </div>

        {error ? <p className="rounded-md bg-destructive/10 px-3 py-2 text-sm text-destructive">{error}</p> : null}

        {loading && !hasLoaded ? (
          <div className="flex items-center justify-center gap-2 py-12 text-sm text-muted-foreground">
            <Loader2 className="size-4 animate-spin" aria-hidden="true" />
            正在检索机厅...
          </div>
        ) : null}

        {!loading && hasLoaded && paged.items.length === 0 ? (
          <div className="rounded-lg border border-dashed bg-muted/40 px-4 py-10 text-center text-sm text-muted-foreground">
            没有找到符合条件的机厅，请调整筛选条件后重试。
          </div>
        ) : null}

        {paged.items.length > 0 ? (
          <ul className={cn("grid gap-2.5", loading && "opacity-60 transition-opacity")} data-testid="arcade-result-list">
            {paged.items.map((item) => {
              const mapped = Boolean(getArcadeAnyPoint(item));
              const itemId = shopIdOf(item);
              const detailHref = itemId !== null ? arcadeDetailPath(itemId) : undefined;
              const distanceText =
                typeof item.distance_m === "number"
                  ? item.distance_m >= 1000
                    ? `${(item.distance_m / 1000).toFixed(1)} km`
                    : `${Math.round(item.distance_m)} m`
                  : null;
              const regionText = `${item.province_name || "-"} / ${item.city_name || "-"} / ${item.county_name || "-"}`;

              return (
                <li key={itemId ?? item.name}>
                  <a
                    href={detailHref}
                    onClick={(event) => {
                      if (itemId === null || !isPlainLeftClick(event)) {
                        return;
                      }
                      event.preventDefault();
                      onOpenShop(item);
                    }}
                    data-testid={`arcade-list-item-${itemId ?? "legacy"}`}
                    className="group flex flex-col gap-2.5 rounded-xl border bg-card px-4 py-3.5 text-left transition hover:border-primary/45 hover:bg-accent/25 focus-visible:outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50 sm:flex-row sm:items-center sm:justify-between sm:gap-4"
                  >
                    <div className="min-w-0 flex-1 grid gap-1.5">
                      <h3 className="truncate text-base font-semibold leading-snug text-foreground transition-colors group-hover:text-primary">
                        {item.name}
                      </h3>
                      <p className="line-clamp-1 text-sm text-muted-foreground">{item.address || "暂无地址"}</p>
                      <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs text-muted-foreground">
                        <span>{regionText}</span>
                        {distanceText ? (
                          <>
                            <span aria-hidden="true">·</span>
                            <span className="font-medium text-primary">{distanceText}</span>
                          </>
                        ) : null}
                      </div>
                      <ArcadeTitleStrip
                        titles={item.titles}
                        arcadeCount={item.arcade_count}
                        maxVisible={10}
                        size="md"
                        className="pt-0.5"
                      />
                    </div>

                    <div className="flex shrink-0 items-center justify-between gap-3 sm:justify-end">
                      <Badge
                        variant="outline"
                        className={cn(
                          "shrink-0 font-normal",
                          mapped ? "border-primary/30 bg-accent text-primary" : "text-muted-foreground"
                        )}
                      >
                        {mapped ? <MapPin aria-hidden="true" /> : null}
                        {mapped ? "地图已定位" : "暂无地图定位"}
                      </Badge>
                      <span className="inline-flex items-center gap-0.5 text-xs font-medium text-muted-foreground transition-colors group-hover:text-primary">
                        查看详情
                        <ChevronRight className="size-3.5 transition-transform group-hover:translate-x-0.5" aria-hidden="true" />
                      </span>
                    </div>
                  </a>
                </li>
              );
            })}
          </ul>
        ) : null}

        <div className="flex items-center justify-between gap-2 border-t pt-3">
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
          <span className="flex items-center gap-1.5 text-sm text-muted-foreground">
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
              className="h-8 w-14 bg-card text-center"
            />
            / {totalPages} 页
          </span>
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
        </div>
      </Card>
    </>
  );
}
