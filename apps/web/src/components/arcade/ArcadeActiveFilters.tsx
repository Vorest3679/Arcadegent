import { RotateCcw, X } from "lucide-react";
import type { ArcadeSortBy, SortOrder } from "@/types";
import { formatSortSummary } from "@/lib/arcade/browserUtils";

export type ActiveFilterChip = {
  key: string;
  label: string;
  onRemove: () => void;
};

type ArcadeActiveFiltersProps = {
  shopName: string;
  titleName: string;
  countryLabel: string;
  regionLabel: string;
  hasArcadesOnly: boolean;
  sortBy: ArcadeSortBy;
  sortOrder: SortOrder;
  disabled?: boolean;
  onRemoveShopName: () => void;
  onRemoveTitleName: () => void;
  onRemoveCountry: () => void;
  onRemoveRegion: () => void;
  onRestoreHasArcadesOnly: () => void;
  onResetSort: () => void;
  onResetAll: () => void;
};

export function ArcadeActiveFilters({
  shopName,
  titleName,
  countryLabel,
  regionLabel,
  hasArcadesOnly,
  sortBy,
  sortOrder,
  disabled = false,
  onRemoveShopName,
  onRemoveTitleName,
  onRemoveCountry,
  onRemoveRegion,
  onRestoreHasArcadesOnly,
  onResetSort,
  onResetAll
}: ArcadeActiveFiltersProps) {
  const chips: ActiveFilterChip[] = [];

  if (countryLabel) {
    chips.push({
      key: "country",
      label: `国家：${countryLabel}`,
      onRemove: onRemoveCountry
    });
  }
  if (regionLabel) {
    chips.push({
      key: "region",
      label: `地区：${regionLabel}`,
      onRemove: onRemoveRegion
    });
  }
  if (shopName.trim()) {
    chips.push({
      key: "shopName",
      label: `关键词：${shopName.trim()}`,
      onRemove: onRemoveShopName
    });
  }
  if (titleName) {
    chips.push({
      key: "titleName",
      label: `游戏种类：${titleName}`,
      onRemove: onRemoveTitleName
    });
  }
  if (!hasArcadesOnly) {
    chips.push({
      key: "hasArcadesOnly",
      label: "包含暂无机台",
      onRemove: onRestoreHasArcadesOnly
    });
  }
  if (sortBy !== "default" || sortOrder !== "desc") {
    chips.push({
      key: "sort",
      label: `排序：${formatSortSummary(sortBy, sortOrder, titleName)}`,
      onRemove: onResetSort
    });
  }

  if (chips.length === 0) {
    return null;
  }

  return (
    <div
      data-testid="arcade-active-filters"
      className="flex flex-wrap items-center gap-1.5"
    >
      {chips.map((chip) => (
        <span
          key={chip.key}
          className="inline-flex items-center gap-1 rounded-full border border-primary/25 bg-accent/70 py-1 pr-1.5 pl-2.5 text-xs font-medium text-accent-foreground"
        >
          <span className="max-w-52 truncate">{chip.label}</span>
          <button
            type="button"
            disabled={disabled}
            onClick={chip.onRemove}
            aria-label={`移除筛选：${chip.label}`}
            className="inline-flex size-4 items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-primary/15 hover:text-foreground disabled:opacity-50"
          >
            <X className="size-3" aria-hidden="true" />
          </button>
        </span>
      ))}
      <button
        type="button"
        disabled={disabled}
        onClick={onResetAll}
        className="inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-xs font-medium text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:opacity-50"
      >
        <RotateCcw className="size-3" aria-hidden="true" />
        清除全部
      </button>
    </div>
  );
}
