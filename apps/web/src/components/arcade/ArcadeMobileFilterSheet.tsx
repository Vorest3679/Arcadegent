import { useEffect, useId, useMemo, useRef, useState } from "react";
import { ArrowDownWideNarrow, ArrowUpNarrowWide, Gamepad2, Globe2, MapPin, RotateCcw, SlidersHorizontal } from "lucide-react";
import { listCities, listCounties, listCountryCities, listProvinces } from "@/api/arcadeApi";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Label } from "@/components/ui/label";
import { CustomSelect, type SelectOptionItem } from "@/components/ui/select";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetFooter,
  SheetHeader,
  SheetTitle
} from "@/components/ui/sheet";
import {
  getAdminLevelLabels,
  isOverseasCountry,
  shouldHideOverseasProvinceCascade
} from "@/lib/arcade/regions";
import { cn } from "@/lib/utils";
import type { ArcadeFilterDraft } from "@/stores/arcadeBrowserStore";
import type { ArcadeSortBy, CountryItem, RegionItem, SortOrder } from "@/types";
import { ArcadeTitleIcon } from "./ArcadeTitleIcon";
import { ARCADE_TITLE_OPTIONS, POPULAR_ARCADE_TITLES } from "./titleOptions";

const SORT_PRESETS: Array<{ value: ArcadeSortBy; label: string; requireTitle?: boolean }> = [
  { value: "default", label: "综合默认" },
  { value: "distance", label: "离我最近" },
  { value: "arcade_count", label: "游戏种类最多" },
  { value: "updated_at", label: "最近更新" },
  { value: "title_quantity", label: "指定游戏种类台数", requireTitle: true }
];

type ArcadeMobileFilterSheetProps = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  countries: CountryItem[];
  initialProvinces: RegionItem[];
  initialCities: RegionItem[];
  initialCountryCities: RegionItem[];
  initialCounties: RegionItem[];
  countryCode: string;
  provinceCode: string;
  cityCode: string;
  countyCode: string;
  titleName: string;
  hasArcadesOnly: boolean;
  sortBy: ArcadeSortBy;
  sortOrder: SortOrder;
  onApply: (patch: ArcadeFilterDraft) => void;
  onReset: () => void;
};

export function ArcadeMobileFilterSheet({
  open,
  onOpenChange,
  countries,
  initialProvinces,
  initialCities,
  initialCountryCities,
  initialCounties,
  countryCode,
  provinceCode,
  cityCode,
  countyCode,
  titleName,
  hasArcadesOnly,
  sortBy,
  sortOrder,
  onApply,
  onReset
}: ArcadeMobileFilterSheetProps) {
  const countryId = useId();
  const provinceId = useId();
  const cityId = useId();
  const countyId = useId();
  const titleSelectId = useId();
  const hasArcadesId = useId();

  const countryRequestIdRef = useRef(0);
  const provinceRequestIdRef = useRef(0);
  const cityRequestIdRef = useRef(0);

  const [draftCountry, setDraftCountry] = useState(countryCode);
  const [draftProvince, setDraftProvince] = useState(provinceCode);
  const [draftCity, setDraftCity] = useState(cityCode);
  const [draftCounty, setDraftCounty] = useState(countyCode);
  const [draftProvinces, setDraftProvinces] = useState<RegionItem[]>(initialProvinces);
  const [draftProvincesCountryKey, setDraftProvincesCountryKey] = useState(
    initialProvinces.length > 0 ? countryCode || "CN" : ""
  );
  const [draftCities, setDraftCities] = useState<RegionItem[]>(initialCities);
  const [draftCitiesProvinceKey, setDraftCitiesProvinceKey] = useState(
    initialCities.length > 0 ? provinceCode : ""
  );
  const [draftCountryCities, setDraftCountryCities] = useState<RegionItem[]>(initialCountryCities);
  const [draftCountryCitiesKey, setDraftCountryCitiesKey] = useState(
    isOverseasCountry(countryCode) && initialCountryCities.length > 0 ? countryCode : ""
  );
  const [draftCounties, setDraftCounties] = useState<RegionItem[]>(initialCounties);
  const [draftCountiesCityKey, setDraftCountiesCityKey] = useState(
    initialCounties.length > 0 ? cityCode : ""
  );
  const [draftTitle, setDraftTitle] = useState(titleName);
  const [draftHasArcadesOnly, setDraftHasArcadesOnly] = useState(hasArcadesOnly);
  const [draftSortBy, setDraftSortBy] = useState<ArcadeSortBy>(sortBy);
  const [draftSortOrder, setDraftSortOrder] = useState<SortOrder>(sortOrder);

  useEffect(() => {
    if (!open) {
      countryRequestIdRef.current += 1;
      provinceRequestIdRef.current += 1;
      cityRequestIdRef.current += 1;
      return;
    }
    countryRequestIdRef.current += 1;
    provinceRequestIdRef.current += 1;
    cityRequestIdRef.current += 1;
    setDraftCountry(countryCode);
    setDraftProvince(provinceCode);
    setDraftCity(cityCode);
    setDraftCounty(countyCode);
    setDraftProvinces(initialProvinces);
    setDraftProvincesCountryKey(initialProvinces.length > 0 ? countryCode || "CN" : "");
    setDraftCities(initialCities);
    setDraftCitiesProvinceKey(initialCities.length > 0 ? provinceCode : "");
    setDraftCountryCities(initialCountryCities);
    setDraftCountryCitiesKey(
      isOverseasCountry(countryCode) && initialCountryCities.length > 0 ? countryCode : ""
    );
    setDraftCounties(initialCounties);
    setDraftCountiesCityKey(initialCounties.length > 0 ? cityCode : "");
    setDraftTitle(titleName);
    setDraftHasArcadesOnly(hasArcadesOnly);
    setDraftSortBy(sortBy);
    setDraftSortOrder(sortOrder);
  }, [
    open,
    countryCode,
    provinceCode,
    cityCode,
    countyCode,
    initialProvinces,
    initialCities,
    initialCountryCities,
    initialCounties,
    titleName,
    hasArcadesOnly,
    sortBy,
    sortOrder
  ]);

  async function handleDraftCountryChange(nextCountry: string) {
    const requestId = ++countryRequestIdRef.current;
    provinceRequestIdRef.current += 1;
    cityRequestIdRef.current += 1;
    const normalized = nextCountry.trim().toUpperCase();
    const targetProvinceKey = normalized || "CN";
    const overseasTarget = isOverseasCountry(normalized);

    setDraftCountry(normalized);
    setDraftProvince("");
    setDraftCity("");
    setDraftCounty("");
    setDraftProvinces([]);
    setDraftProvincesCountryKey("");
    setDraftCities([]);
    setDraftCitiesProvinceKey("");
    setDraftCountryCities([]);
    setDraftCountryCitiesKey("");
    setDraftCounties([]);
    setDraftCountiesCityKey("");

    const [provsResult, cCitiesResult] = await Promise.allSettled([
      listProvinces(normalized || undefined),
      overseasTarget ? listCountryCities(normalized) : Promise.resolve([])
    ]);
    if (requestId !== countryRequestIdRef.current) {
      return;
    }
    if (provsResult.status === "fulfilled") {
      setDraftProvinces(provsResult.value);
      setDraftProvincesCountryKey(targetProvinceKey);
    }
    if (overseasTarget && cCitiesResult.status === "fulfilled") {
      setDraftCountryCities(cCitiesResult.value);
      setDraftCountryCitiesKey(normalized);
    }
  }

  async function handleDraftProvinceChange(nextProvince: string) {
    const requestId = ++provinceRequestIdRef.current;
    cityRequestIdRef.current += 1;
    setDraftProvince(nextProvince);
    setDraftCity("");
    setDraftCounty("");
    setDraftCities([]);
    setDraftCitiesProvinceKey("");
    setDraftCounties([]);
    setDraftCountiesCityKey("");
    if (!nextProvince) {
      return;
    }
    try {
      const rows = await listCities(nextProvince);
      if (requestId !== provinceRequestIdRef.current) {
        return;
      }
      setDraftCities(rows);
      setDraftCitiesProvinceKey(nextProvince);
    } catch {
      if (requestId !== provinceRequestIdRef.current) {
        return;
      }
      setDraftCities([]);
      setDraftCitiesProvinceKey("");
    }
  }

  async function handleDraftCityChange(nextCity: string) {
    const requestId = ++cityRequestIdRef.current;
    setDraftCity(nextCity);
    setDraftCounty("");
    setDraftCounties([]);
    setDraftCountiesCityKey("");
    if (!nextCity || isOverseasCountry(draftCountry)) {
      return;
    }
    try {
      const rows = await listCounties(nextCity);
      if (requestId !== cityRequestIdRef.current) {
        return;
      }
      setDraftCounties(rows);
      setDraftCountiesCityKey(nextCity);
    } catch {
      if (requestId !== cityRequestIdRef.current) {
        return;
      }
      setDraftCounties([]);
      setDraftCountiesCityKey("");
    }
  }

  function handleDraftSortSelect(nextSort: ArcadeSortBy) {
    setDraftSortBy(nextSort);
    if (nextSort === "distance") {
      setDraftSortOrder("asc");
    } else if (draftSortBy === "distance") {
      setDraftSortOrder("desc");
    }
  }

  function handleApply() {
    const targetProvinceKey = draftCountry || "CN";
    const targetCountryCitiesKey = isOverseasCountry(draftCountry) ? draftCountry : "";
    const provincesMatch = draftProvincesCountryKey === targetProvinceKey;
    const countryCitiesMatch =
      Boolean(targetCountryCitiesKey) && draftCountryCitiesKey === targetCountryCitiesKey;
    const citiesMatch = Boolean(draftProvince) && draftCitiesProvinceKey === draftProvince;
    const countiesMatch =
      Boolean(draftCity) && !isOverseasCountry(draftCountry) && draftCountiesCityKey === draftCity;

    onApply({
      countryCode: draftCountry,
      provinceCode: draftProvince,
      cityCode: draftCity,
      countyCode: draftCounty,
      provinces: provincesMatch ? draftProvinces : [],
      provincesCountryKey: provincesMatch ? targetProvinceKey : "",
      cities: citiesMatch ? draftCities : [],
      citiesProvinceKey: citiesMatch ? draftProvince : "",
      countryCities: countryCitiesMatch ? draftCountryCities : [],
      countryCitiesKey: countryCitiesMatch ? targetCountryCitiesKey : "",
      counties: countiesMatch ? draftCounties : [],
      countiesCityKey: countiesMatch ? draftCity : "",
      titleName: draftTitle,
      hasArcadesOnly: draftHasArcadesOnly,
      sortBy: !draftTitle && draftSortBy === "title_quantity" ? "default" : draftSortBy,
      sortOrder: draftSortOrder
    });
    onOpenChange(false);
  }

  function handleReset() {
    onReset();
    onOpenChange(false);
  }

  const overseas = isOverseasCountry(draftCountry);
  const adminLabels = getAdminLevelLabels(draftCountry);
  const draftRegionLoaded = draftProvincesCountryKey === (draftCountry || "CN");
  const hideOverseasCascade =
    draftCountry === "SG"
    || (draftRegionLoaded && shouldHideOverseasProvinceCascade(draftCountry, draftProvinces, draftCountryCities));
  const topOverseasCities = overseas && draftCountryCities.length > 1 ? draftCountryCities.slice(0, 8) : [];

  const countryOptions = useMemo<SelectOptionItem[]>(
    () => [
      ...countries.map((item) => ({
        value: item.code,
        label: item.name,
        meta: item.count > 0 ? item.count : undefined
      })),
      { value: "", label: "全球全部" }
    ],
    [countries]
  );

  const provinceOptions = useMemo<SelectOptionItem[]>(
    () => [
      { value: "", label: "全部" },
      ...draftProvinces.map((row) => ({
        value: row.code,
        label: row.name,
        meta: overseas && typeof row.count === "number" ? row.count : undefined
      }))
    ],
    [draftProvinces, overseas]
  );

  const cityRows = draftProvince ? draftCities : overseas ? draftCountryCities : [];
  const cityOptions = useMemo<SelectOptionItem[]>(
    () => [
      { value: "", label: "全部" },
      ...cityRows.map((row) => ({
        value: row.code,
        label: row.name,
        meta: overseas && typeof row.count === "number" ? row.count : undefined
      }))
    ],
    [cityRows, overseas]
  );

  const countyOptions = useMemo<SelectOptionItem[]>(
    () => [
      { value: "", label: "全部" },
      ...draftCounties.map((row) => ({ value: row.code, label: row.name }))
    ],
    [draftCounties]
  );

  const titleOptions = useMemo<SelectOptionItem[]>(
    () => [
      { value: "", label: "全部游戏种类" },
      ...ARCADE_TITLE_OPTIONS.map((title) => ({
        value: title,
        label: title,
        leading: <ArcadeTitleIcon titleName={title} size="xs" fallbackStyle="tile" />
      }))
    ],
    []
  );

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent
        side="bottom"
        data-testid="arcade-mobile-filter-sheet"
        className="flex h-[min(86dvh,680px)] flex-col gap-0 overflow-hidden rounded-t-2xl bg-popover p-0 pb-[var(--safe-bottom)] data-[state=open]:duration-300"
      >
        <div className="flex shrink-0 justify-center pt-2.5 pb-1">
          <span className="h-1 w-10 rounded-full bg-border" aria-hidden="true" />
        </div>

        <SheetHeader className="shrink-0 border-b px-5 pt-1 pb-3.5 pr-12 text-left">
          <SheetTitle className="flex items-center gap-2 text-base">
            <SlidersHorizontal className="size-4 text-primary" aria-hidden="true" />
            筛选与排序
          </SheetTitle>
          <SheetDescription className="text-xs">
            选择国家/地区、游戏种类与排序规则，点击底部按钮应用筛选。
          </SheetDescription>
        </SheetHeader>

        <div className="min-h-0 flex-1 overflow-y-auto px-5 py-4">
          <div className="grid gap-5">
            <section className="grid gap-2.5">
              <div className="flex items-center justify-between">
                <h3 className="text-xs font-semibold text-foreground/90">排序方式</h3>
                {draftSortBy !== "default" ? (
                  <div className="inline-flex rounded-lg border bg-muted/60 p-0.5 text-xs">
                    <button
                      type="button"
                      onClick={() => setDraftSortOrder("desc")}
                      className={cn(
                        "inline-flex items-center gap-1 rounded-md px-2 py-1 font-medium transition-colors",
                        draftSortOrder === "desc"
                          ? "bg-card text-primary shadow-xs"
                          : "text-muted-foreground hover:text-foreground"
                      )}
                    >
                      <ArrowDownWideNarrow className="size-3" aria-hidden="true" />
                      降序
                    </button>
                    <button
                      type="button"
                      onClick={() => setDraftSortOrder("asc")}
                      className={cn(
                        "inline-flex items-center gap-1 rounded-md px-2 py-1 font-medium transition-colors",
                        draftSortOrder === "asc"
                          ? "bg-card text-primary shadow-xs"
                          : "text-muted-foreground hover:text-foreground"
                      )}
                    >
                      <ArrowUpNarrowWide className="size-3" aria-hidden="true" />
                      升序
                    </button>
                  </div>
                ) : null}
              </div>
              <div className="grid grid-cols-2 gap-2">
                {SORT_PRESETS.map((preset) => {
                  if (preset.value === "title_quantity" && !draftTitle) {
                    return null;
                  }
                  const disabled = Boolean(preset.requireTitle && !draftTitle);
                  const active = draftSortBy === preset.value;
                  const label = preset.value === "title_quantity" && draftTitle
                    ? `${draftTitle}机台数`
                    : preset.label;
                  return (
                    <button
                      key={preset.value}
                      type="button"
                      disabled={disabled}
                      title={label}
                      onClick={() => handleDraftSortSelect(preset.value)}
                      className={cn(
                        "flex h-9 items-center justify-center rounded-xl border px-3 text-xs font-medium transition-all disabled:cursor-not-allowed disabled:opacity-45",
                        active
                          ? "border-primary bg-accent text-primary shadow-xs"
                          : "bg-background/60 text-foreground hover:border-primary/40"
                      )}
                    >
                      <span className="truncate">{label}</span>
                    </button>
                  );
                })}
              </div>
            </section>

            <section className="grid gap-2.5 border-t pt-4">
              <div className="flex items-center gap-1.5 text-xs font-semibold text-foreground/90">
                <Globe2 className="size-3.5 text-primary" aria-hidden="true" />
                <span>国家与地区</span>
              </div>

              {countries.length > 0 ? (
                <div className="grid gap-1">
                  <Label htmlFor={countryId} className="text-xs font-normal text-muted-foreground">国家 / 地区</Label>
                  <CustomSelect
                    id={countryId}
                    aria-label="国家 / 地区"
                    data-testid="arcade-country-filter"
                    value={draftCountry}
                    options={countryOptions}
                    placeholder="中国"
                    onValueChange={(nextCountry) => void handleDraftCountryChange(nextCountry)}
                    className="bg-background/60"
                  />
                </div>
              ) : null}

              {topOverseasCities.length > 0 ? (
                <div className="grid gap-1.5" data-testid="arcade-overseas-hot-cities">
                  <span className="flex items-center gap-1 text-[11px] font-medium text-muted-foreground">
                    <MapPin className="size-3 text-primary" aria-hidden="true" />
                    热门城市直选
                  </span>
                  <div className="flex flex-wrap gap-1.5">
                    {topOverseasCities.map((city) => {
                      const active = draftCity === city.code;
                      return (
                        <button
                          key={city.code}
                          type="button"
                          onClick={() => {
                            setDraftProvince("");
                            setDraftCities([]);
                            setDraftCity(active ? "" : city.code);
                            setDraftCounty("");
                          }}
                          className={cn(
                            "inline-flex items-center gap-1 rounded-full border px-2.5 py-1 text-xs font-medium transition-colors",
                            active
                              ? "border-primary/30 bg-accent text-accent-foreground"
                              : "bg-background/60 text-foreground hover:border-primary/40"
                          )}
                        >
                          <span>{city.name}</span>
                          {typeof city.count === "number" ? (
                            <span className={cn("text-[10px]", active ? "opacity-85" : "text-muted-foreground")}>
                              {city.count}
                            </span>
                          ) : null}
                        </button>
                      );
                    })}
                  </div>
                </div>
              ) : null}

              {!hideOverseasCascade ? (
                <div className={cn("grid gap-2.5", adminLabels.tertiary ? "sm:grid-cols-3" : "sm:grid-cols-2")}>
                  <div className="grid gap-1">
                    <Label htmlFor={provinceId} className="text-xs font-normal text-muted-foreground">
                      {adminLabels.primary}
                    </Label>
                    <CustomSelect
                      id={provinceId}
                      aria-label={adminLabels.primary}
                      value={draftProvince}
                      options={provinceOptions}
                      placeholder="全部"
                      onValueChange={(nextProvince) => void handleDraftProvinceChange(nextProvince)}
                      className="bg-background/60"
                    />
                  </div>
                  <div className="grid gap-1">
                    <Label htmlFor={cityId} className="text-xs font-normal text-muted-foreground">
                      {adminLabels.secondary}
                    </Label>
                    <CustomSelect
                      id={cityId}
                      aria-label={adminLabels.secondary}
                      value={draftCity}
                      disabled={!draftProvince && !overseas}
                      options={cityOptions}
                      placeholder="全部"
                      onValueChange={(nextCity) => void handleDraftCityChange(nextCity)}
                      className="bg-background/60"
                    />
                  </div>
                  {adminLabels.tertiary ? (
                    <div className="grid gap-1">
                      <Label htmlFor={countyId} className="text-xs font-normal text-muted-foreground">
                        {adminLabels.tertiary}
                      </Label>
                      <CustomSelect
                        id={countyId}
                        aria-label={adminLabels.tertiary}
                        value={draftCounty}
                        disabled={!draftCity}
                        options={countyOptions}
                        placeholder="全部"
                        onValueChange={setDraftCounty}
                        className="bg-background/60"
                      />
                    </div>
                  ) : null}
                </div>
              ) : (
                <p className="rounded-lg bg-muted/60 px-3 py-2 text-xs text-muted-foreground">
                  该地区已直接覆盖全部机厅，无需再选下级区划。
                </p>
              )}
            </section>

            <section className="grid gap-2.5 border-t pt-4">
              <div className="flex items-center gap-1.5 text-xs font-semibold text-foreground/90">
                <Gamepad2 className="size-3.5 text-primary" aria-hidden="true" />
                <span>游戏种类筛选</span>
              </div>
              <div className="flex flex-wrap gap-1.5">
                {POPULAR_ARCADE_TITLES.slice(0, 8).map((title) => {
                  const active = draftTitle === title;
                  return (
                    <button
                      key={title}
                      type="button"
                      onClick={() => setDraftTitle(active ? "" : title)}
                      className={cn(
                        "inline-flex items-center gap-1.5 rounded-full border py-1 pr-2.5 pl-1.5 text-xs font-medium transition-colors",
                        active
                          ? "border-primary bg-accent text-primary"
                          : "bg-background/60 text-foreground hover:border-primary/40"
                      )}
                    >
                      <ArcadeTitleIcon titleName={title} size="xs" fallbackStyle="tile" />
                      <span>{title}</span>
                    </button>
                  );
                })}
              </div>
              <div className="grid gap-1">
                <Label htmlFor={titleSelectId} className="text-xs font-normal text-muted-foreground">
                  全部游戏种类列表
                </Label>
                <CustomSelect
                  id={titleSelectId}
                  aria-label="全部游戏种类列表"
                  data-testid="arcade-title-filter"
                  value={draftTitle}
                  options={titleOptions}
                  placeholder="全部游戏种类"
                  onValueChange={setDraftTitle}
                  className="bg-background/60"
                />
              </div>
            </section>

            <section className="border-t pt-4">
              <label
                htmlFor={hasArcadesId}
                className="flex cursor-pointer items-start gap-2.5 rounded-xl border bg-background/60 p-3"
              >
                <Checkbox
                  id={hasArcadesId}
                  checked={draftHasArcadesOnly}
                  onCheckedChange={(checked) => setDraftHasArcadesOnly(checked === true)}
                  className="mt-0.5"
                />
                <span className="grid gap-0.5">
                  <span className="text-sm font-medium text-foreground">仅看有机台</span>
                  <span className="text-xs text-muted-foreground">隐藏暂未登记任何机台的机厅</span>
                </span>
              </label>
            </section>
          </div>
        </div>

        <SheetFooter className="shrink-0 flex-row items-center gap-2.5 border-t bg-popover px-5 py-3.5">
          <Button
            type="button"
            variant="outline"
            onClick={handleReset}
            className="bg-background/70"
          >
            <RotateCcw className="size-4" aria-hidden="true" />
            重置
          </Button>
          <Button
            type="button"
            onClick={handleApply}
            data-testid="arcade-mobile-filter-apply"
            className="flex-1"
          >
            应用筛选
          </Button>
        </SheetFooter>
      </SheetContent>
    </Sheet>
  );
}
