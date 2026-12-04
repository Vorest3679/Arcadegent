import { useId, type ReactNode } from "react";
import { Gamepad2, MapPin, RotateCcw, SlidersHorizontal } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { Label } from "@/components/ui/label";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import type { ArcadeFilterDraft } from "@/stores/arcadeBrowserStore";
import type { RegionItem } from "@/types";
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

function SelectField({
  label,
  value,
  rows,
  disabled,
  onChange
}: {
  label: string;
  value: string;
  rows: RegionItem[];
  disabled?: boolean;
  onChange: (value: string) => void;
}) {
  const id = useId();
  return (
    <div className="grid gap-1">
      <Label htmlFor={id} className="text-xs font-normal text-muted-foreground">
        {label}
      </Label>
      <NativeSelect
        id={id}
        value={value}
        disabled={disabled}
        onChange={(event) => onChange(event.target.value)}
        className="h-9 bg-background/60 text-sm"
      >
        <NativeSelectOption value="">全部</NativeSelectOption>
        {rows.map((row) => (
          <NativeSelectOption value={row.code} key={row.code}>
            {row.name}
          </NativeSelectOption>
        ))}
      </NativeSelect>
    </div>
  );
}

type ArcadeFilterSidebarProps = {
  provinces: RegionItem[];
  cities: RegionItem[];
  counties: RegionItem[];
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
  provinces,
  cities,
  counties,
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
  const titleSelectId = useId();
  const hasArcadesId = useId();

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

        <FilterBlock icon={<MapPin className="size-3.5" aria-hidden="true" />} title="所在地区">
          <div className="grid gap-2.5">
            <SelectField
              label="省份"
              value={provinceCode}
              rows={provinces}
              onChange={(nextProvince) => onApplyPatch({ provinceCode: nextProvince })}
            />
            <SelectField
              label="城市"
              value={cityCode}
              rows={cities}
              disabled={!provinceCode}
              onChange={(nextCity) => onApplyPatch({ cityCode: nextCity })}
            />
            <SelectField
              label="区县"
              value={countyCode}
              rows={counties}
              disabled={!cityCode}
              onChange={(nextCounty) => onApplyPatch({ countyCode: nextCounty })}
            />
          </div>
        </FilterBlock>

        <FilterBlock icon={<Gamepad2 className="size-3.5" aria-hidden="true" />} title="机种目录">
          <div className="grid gap-1">
            <Label htmlFor={titleSelectId} className="text-xs font-normal text-muted-foreground">
              全部机种（含冷门机台）
            </Label>
            <NativeSelect
              id={titleSelectId}
              data-testid="arcade-title-filter"
              value={titleName}
              onChange={(event) => onApplyPatch({ titleName: event.target.value })}
              className="h-9 bg-background/60 text-sm"
            >
              <NativeSelectOption value="">全部机种</NativeSelectOption>
              {ARCADE_TITLE_OPTIONS.map((title) => (
                <NativeSelectOption value={title} key={title}>
                  {title}
                </NativeSelectOption>
              ))}
            </NativeSelect>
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
