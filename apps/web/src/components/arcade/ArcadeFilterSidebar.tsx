import { useId, useMemo, type ReactNode } from "react";
import { Gamepad2, Globe2, MapPin, RotateCcw, SlidersHorizontal } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { Label } from "@/components/ui/label";
import { CustomSelect, type SelectOptionItem } from "@/components/ui/select";
import {
  getAdminLevelLabels,
  isOverseasCountry,
  shouldHideOverseasProvinceCascade
} from "@/lib/arcade/regions";
import { cn } from "@/lib/utils";
import type { ArcadeFilterDraft } from "@/stores/arcadeBrowserStore";
import type { CountryItem, RegionItem } from "@/types";
import { ArcadeTitleIcon } from "./ArcadeTitleIcon";
import { ARCADE_TITLE_OPTIONS } from "./titleOptions";

function FilterBlock({
  icon,
  title,
  children
}: {
  icon: ReactNode;
  title: string;
  children: ReactNode;
}) {
  return (
    <section className="grid gap-2.5 border-t pt-4 first:border-t-0 first:pt-0">
      <div className="flex items-center gap-1.5 text-xs font-semibold tracking-wide text-foreground/90">
        <span className="text-primary">{icon}</span>
        <span>{title}</span>
      </div>
      {children}
    </section>
  );
}

function RegionSelectField({
  label,
  value,
  rows,
  disabled,
  showCount = false,
  onChange
}: {
  label: string;
  value: string;
  rows: RegionItem[];
  disabled?: boolean;
  showCount?: boolean;
  onChange: (value: string) => void;
}) {
  const id = useId();
  const options = useMemo<SelectOptionItem[]>(
    () => [
      { value: "", label: "全部" },
      ...rows.map((row) => ({
        value: row.code,
        label: row.name,
        meta: showCount && typeof row.count === "number" ? row.count : undefined
      }))
    ],
    [rows, showCount]
  );

  return (
    <div className="grid gap-1">
      <Label htmlFor={id} className="text-xs font-normal text-muted-foreground">
        {label}
      </Label>
      <CustomSelect
        id={id}
        aria-label={label}
        value={value}
        disabled={disabled}
        options={options}
        placeholder="全部"
        onValueChange={onChange}
        className="bg-background/60"
      />
    </div>
  );
}

type ArcadeFilterSidebarProps = {
  countries: CountryItem[];
  provinces: RegionItem[];
  cities: RegionItem[];
  countryCities: RegionItem[];
  counties: RegionItem[];
  countryCode: string;
  provinceCode: string;
  cityCode: string;
  countyCode: string;
  titleName: string;
  hasArcadesOnly: boolean;
  activeFilterCount: number;
  loading: boolean;
  onApplyPatch: (patch: ArcadeFilterDraft) => void;
  onReset: () => void;
};

export function ArcadeFilterSidebar({
  countries,
  provinces,
  cities,
  countryCities,
  counties,
  countryCode,
  provinceCode,
  cityCode,
  countyCode,
  titleName,
  hasArcadesOnly,
  activeFilterCount,
  loading,
  onApplyPatch,
  onReset
}: ArcadeFilterSidebarProps) {
  const countrySelectId = useId();
  const titleSelectId = useId();
  const hasArcadesId = useId();

  const overseas = isOverseasCountry(countryCode);
  const adminLabels = getAdminLevelLabels(countryCode);
  const hideOverseasCascade = shouldHideOverseasProvinceCascade(countryCode, provinces, countryCities);
  const topOverseasCities = overseas && countryCities.length > 1 ? countryCities.slice(0, 8) : [];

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
    <aside aria-label="机厅筛选面板" className="w-[268px] shrink-0">
      <Card className="sticky top-5 gap-4 p-4 shadow-xs">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <SlidersHorizontal className="size-4 text-primary" aria-hidden="true" />
            <h2 className="text-sm font-semibold">筛选条件</h2>
            {activeFilterCount > 0 ? (
              <Badge variant="secondary" className="h-5 rounded-full bg-accent px-2 text-[11px] text-primary">
                {activeFilterCount}
              </Badge>
            ) : null}
          </div>
          <Button
            type="button"
            variant="ghost"
            size="xs"
            disabled={loading || activeFilterCount === 0}
            onClick={onReset}
            className="h-7 px-2 text-xs text-muted-foreground hover:text-foreground"
          >
            <RotateCcw className="size-3" aria-hidden="true" />
            重置
          </Button>
        </div>

        <FilterBlock icon={<Globe2 className="size-3.5" aria-hidden="true" />} title="国家与地区">
          <div className="grid gap-2.5">
            {countries.length > 0 ? (
              <div className="grid gap-1">
                <Label htmlFor={countrySelectId} className="text-xs font-normal text-muted-foreground">
                  国家 / 地区
                </Label>
                <CustomSelect
                  id={countrySelectId}
                  aria-label="国家 / 地区"
                  data-testid="arcade-country-filter"
                  value={countryCode}
                  options={countryOptions}
                  placeholder="中国"
                  onValueChange={(nextCountry) => onApplyPatch({ countryCode: nextCountry })}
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
                    const active = cityCode === city.code;
                    return (
                      <button
                        key={city.code}
                        type="button"
                        disabled={loading}
                        onClick={() => onApplyPatch({ provinceCode: "", cityCode: active ? "" : city.code, countyCode: "" })}
                        className={cn(
                          "inline-flex items-center gap-1 rounded-full border px-2.5 py-1 text-[11px] font-medium transition-colors",
                          active
                            ? "border-primary/30 bg-accent text-accent-foreground"
                            : "bg-background/60 text-foreground hover:border-primary/40 hover:bg-accent/60"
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
              <>
                <RegionSelectField
                  label={adminLabels.primary}
                  value={provinceCode}
                  rows={provinces}
                  showCount={overseas}
                  onChange={(nextProvince) => onApplyPatch({ provinceCode: nextProvince })}
                />
                <RegionSelectField
                  label={adminLabels.secondary}
                  value={cityCode}
                  rows={provinceCode ? cities : overseas ? countryCities : []}
                  disabled={!provinceCode && !overseas}
                  showCount={overseas}
                  onChange={(nextCity) => onApplyPatch({ cityCode: nextCity })}
                />
                {adminLabels.tertiary ? (
                  <RegionSelectField
                    label={adminLabels.tertiary}
                    value={countyCode}
                    rows={counties}
                    disabled={!cityCode}
                    onChange={(nextCounty) => onApplyPatch({ countyCode: nextCounty })}
                  />
                ) : null}
              </>
            ) : (
              <p className="rounded-lg bg-muted/60 px-2.5 py-2 text-[11px] text-muted-foreground">
                该地区已直接展示全部机厅，无需再选下级区划。
              </p>
            )}
          </div>
        </FilterBlock>

        <FilterBlock icon={<Gamepad2 className="size-3.5" aria-hidden="true" />} title="游戏种类目录">
          <div className="grid gap-1">
            <Label htmlFor={titleSelectId} className="text-xs font-normal text-muted-foreground">
              全部游戏种类（含海外与冷门机台）
            </Label>
            <CustomSelect
              id={titleSelectId}
              aria-label="全部游戏种类"
              data-testid="arcade-title-filter"
              value={titleName}
              options={titleOptions}
              placeholder="全部游戏种类"
              onValueChange={(nextTitle) => onApplyPatch({ titleName: nextTitle })}
              className="bg-background/60"
            />
          </div>
        </FilterBlock>

        <FilterBlock icon={<SlidersHorizontal className="size-3.5" aria-hidden="true" />} title="机台条件">
          <label
            htmlFor={hasArcadesId}
            className="flex cursor-pointer items-start gap-2.5 rounded-xl border bg-background/50 p-3 transition-colors hover:border-primary/35 hover:bg-accent/30"
          >
            <Checkbox
              id={hasArcadesId}
              checked={hasArcadesOnly}
              onCheckedChange={(checked) => onApplyPatch({ hasArcadesOnly: checked === true })}
              className="mt-0.5"
            />
            <span className="grid gap-0.5">
              <span className="text-xs font-medium text-foreground">仅看有机台</span>
              <span className="text-[11px] leading-relaxed text-muted-foreground">
                过滤暂未登记任何音游机台的店铺
              </span>
            </span>
          </label>
        </FilterBlock>
      </Card>
    </aside>
  );
}
