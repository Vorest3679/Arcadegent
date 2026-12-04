import { useEffect, useId, useState } from "react";
import { ArrowDownWideNarrow, ArrowUpNarrowWide, Gamepad2, MapPin, RotateCcw, SlidersHorizontal } from "lucide-react";
import { listCities, listCounties } from "@/api/arcadeApi";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Label } from "@/components/ui/label";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetFooter,
  SheetHeader,
  SheetTitle
} from "@/components/ui/sheet";
import { cn } from "@/lib/utils";
import type { ArcadeFilterDraft } from "@/stores/arcadeBrowserStore";
import type { ArcadeSortBy, RegionItem, SortOrder } from "@/types";
import { ArcadeTitleIcon } from "./ArcadeTitleIcon";
import { ARCADE_TITLE_OPTIONS, POPULAR_ARCADE_TITLES } from "./titleOptions";

const SORT_PRESETS: Array<{ value: ArcadeSortBy; label: string; requireTitle?: boolean }> = [
  { value: "default", label: "综合默认" },
  { value: "distance", label: "离我最近" },
  { value: "arcade_count", label: "机种最多" },
  { value: "updated_at", label: "最近更新" },
  { value: "title_quantity", label: "指定机种台数", requireTitle: true },
  { value: "id", label: "按编号" }
];

type ArcadeMobileFilterSheetProps = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  provinces: RegionItem[];
  initialCities: RegionItem[];
  initialCounties: RegionItem[];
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
  provinces,
  initialCities,
  initialCounties,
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
  const provinceId = useId();
  const cityId = useId();
  const countyId = useId();
  const titleSelectId = useId();
  const hasArcadesId = useId();

  const [draftProvince, setDraftProvince] = useState(provinceCode);
  const [draftCity, setDraftCity] = useState(cityCode);
  const [draftCounty, setDraftCounty] = useState(countyCode);
  const [draftCities, setDraftCities] = useState<RegionItem[]>(initialCities);
  const [draftCounties, setDraftCounties] = useState<RegionItem[]>(initialCounties);
  const [draftTitle, setDraftTitle] = useState(titleName);
  const [draftHasArcadesOnly, setDraftHasArcadesOnly] = useState(hasArcadesOnly);
  const [draftSortBy, setDraftSortBy] = useState<ArcadeSortBy>(sortBy);
  const [draftSortOrder, setDraftSortOrder] = useState<SortOrder>(sortOrder);

  useEffect(() => {
    if (!open) {
      return;
    }
    setDraftProvince(provinceCode);
    setDraftCity(cityCode);
    setDraftCounty(countyCode);
    setDraftCities(initialCities);
    setDraftCounties(initialCounties);
    setDraftTitle(titleName);
    setDraftHasArcadesOnly(hasArcadesOnly);
    setDraftSortBy(sortBy);
    setDraftSortOrder(sortOrder);
  }, [
    open,
    provinceCode,
    cityCode,
    countyCode,
    initialCities,
    initialCounties,
    titleName,
    hasArcadesOnly,
    sortBy,
    sortOrder
  ]);

  async function handleDraftProvinceChange(nextProvince: string) {
    setDraftProvince(nextProvince);
    setDraftCity("");
    setDraftCounty("");
    setDraftCounties([]);
    if (!nextProvince) {
      setDraftCities([]);
      return;
    }
    try {
      const rows = await listCities(nextProvince);
      setDraftCities(rows);
    } catch {
      setDraftCities([]);
    }
  }

  async function handleDraftCityChange(nextCity: string) {
    setDraftCity(nextCity);
    setDraftCounty("");
    if (!nextCity) {
      setDraftCounties([]);
      return;
    }
    try {
      const rows = await listCounties(nextCity);
      setDraftCounties(rows);
    } catch {
      setDraftCounties([]);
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
    onApply({
      provinceCode: draftProvince,
      cityCode: draftCity,
      countyCode: draftCounty,
      cities: draftCities,
      counties: draftCounties,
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
            选择地区、机种与排序规则，点击底部按钮应用筛选。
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
                const disabled = Boolean(preset.requireTitle && !draftTitle);
                const active = draftSortBy === preset.value;
                return (
                  <button
                    key={preset.value}
                    type="button"
                    disabled={disabled}
                    onClick={() => handleDraftSortSelect(preset.value)}
                    className={cn(
                      "flex h-9 items-center justify-center rounded-xl border px-3 text-xs font-medium transition-all disabled:cursor-not-allowed disabled:opacity-45",
                      active
                        ? "border-primary bg-accent text-primary shadow-xs"
                        : "bg-background/60 text-foreground hover:border-primary/40"
                    )}
                  >
                    {preset.label}
                  </button>
                );
              })}
            </div>
          </section>

          <section className="grid gap-2.5 border-t pt-4">
            <div className="flex items-center gap-1.5 text-xs font-semibold text-foreground/90">
              <MapPin className="size-3.5 text-primary" aria-hidden="true" />
              <span>所在地区</span>
            </div>
            <div className="grid gap-2.5 sm:grid-cols-3">
              <div className="grid gap-1">
                <Label htmlFor={provinceId} className="text-xs font-normal text-muted-foreground">省份</Label>
                <NativeSelect
                  id={provinceId}
                  value={draftProvince}
                  onChange={(event) => void handleDraftProvinceChange(event.target.value)}
                  className="bg-background/60"
                >
                  <NativeSelectOption value="">全部</NativeSelectOption>
                  {provinces.map((row) => (
                    <NativeSelectOption value={row.code} key={row.code}>{row.name}</NativeSelectOption>
                  ))}
                </NativeSelect>
              </div>
              <div className="grid gap-1">
                <Label htmlFor={cityId} className="text-xs font-normal text-muted-foreground">城市</Label>
                <NativeSelect
                  id={cityId}
                  value={draftCity}
                  disabled={!draftProvince}
                  onChange={(event) => void handleDraftCityChange(event.target.value)}
                  className="bg-background/60"
                >
                  <NativeSelectOption value="">全部</NativeSelectOption>
                  {draftCities.map((row) => (
                    <NativeSelectOption value={row.code} key={row.code}>{row.name}</NativeSelectOption>
                  ))}
                </NativeSelect>
              </div>
              <div className="grid gap-1">
                <Label htmlFor={countyId} className="text-xs font-normal text-muted-foreground">区县</Label>
                <NativeSelect
                  id={countyId}
                  value={draftCounty}
                  disabled={!draftCity}
                  onChange={(event) => setDraftCounty(event.target.value)}
                  className="bg-background/60"
                >
                  <NativeSelectOption value="">全部</NativeSelectOption>
                  {draftCounties.map((row) => (
                    <NativeSelectOption value={row.code} key={row.code}>{row.name}</NativeSelectOption>
                  ))}
                </NativeSelect>
              </div>
            </div>
          </section>

          <section className="grid gap-2.5 border-t pt-4">
            <div className="flex items-center gap-1.5 text-xs font-semibold text-foreground/90">
              <Gamepad2 className="size-3.5 text-primary" aria-hidden="true" />
              <span>机种筛选</span>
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
                全部机种列表
              </Label>
              <NativeSelect
                id={titleSelectId}
                data-testid="arcade-title-filter"
                value={draftTitle}
                onChange={(event) => setDraftTitle(event.target.value)}
                className="bg-background/60"
              >
                <NativeSelectOption value="">全部机种</NativeSelectOption>
                {ARCADE_TITLE_OPTIONS.map((title) => (
                  <NativeSelectOption value={title} key={title}>{title}</NativeSelectOption>
                ))}
              </NativeSelect>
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
