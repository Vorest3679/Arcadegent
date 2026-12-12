import { useEffect, useMemo, useRef, useState } from "react";
import { ChevronDown, Compass, Globe2, MapPin, Search, X } from "lucide-react";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle
} from "@/components/ui/sheet";
import { useMediaQuery } from "@/hooks/useMediaQuery";
import {
  CONTINENT_TABS,
  type ContinentKey,
  DEFAULT_COUNTRY_CODE,
  type DestinationShortcut,
  HOT_DESTINATIONS,
  filterCountriesByContinent,
  getCountryContinent,
  getCountryDisplayName,
  matchCountries
} from "@/lib/arcade/regions";
import { cn } from "@/lib/utils";
import type { ClientLocationContext, CountryItem } from "@/types";

type DestinationSelection = {
  countryCode: string;
  provinceCode?: string;
  cityCode?: string;
};

type ArcadeDestinationPickerProps = {
  countries: CountryItem[];
  countryCode: string;
  activeLocationSummary: string;
  clientLocation: ClientLocationContext | null;
  disabled?: boolean;
  onSelect: (selection: DestinationSelection) => void;
};

function DestinationPickerBody({
  countries,
  countryCode,
  clientLocation,
  onPick
}: {
  countries: CountryItem[];
  countryCode: string;
  clientLocation: ClientLocationContext | null;
  onPick: (selection: DestinationSelection) => void;
}) {
  const [query, setQuery] = useState("");
  const [continent, setContinent] = useState<ContinentKey>("all");

  const visibleTabs = useMemo(() => {
    const populatedContinents = new Set(countries.map((item) => getCountryContinent(item.code)));
    if (populatedContinents.size <= 1) {
      return CONTINENT_TABS.filter((tab) => tab.key === "all");
    }
    return CONTINENT_TABS.filter((tab) => tab.key === "all" || populatedContinents.has(tab.key));
  }, [countries]);

  const availableCodes = useMemo(
    () => new Set(countries.map((item) => item.code.toUpperCase())),
    [countries]
  );

  const visibleShortcuts = useMemo(() => {
    if (availableCodes.size <= 1) {
      return HOT_DESTINATIONS.filter((item) => availableCodes.size === 0 || availableCodes.has(item.countryCode));
    }
    return HOT_DESTINATIONS.filter((item) => availableCodes.has(item.countryCode));
  }, [availableCodes]);

  const detectedCountry = useMemo(() => {
    const code = clientLocation?.country_code?.trim().toUpperCase();
    if (!code || code === countryCode) {
      return null;
    }
    return countries.find((item) => item.code.toUpperCase() === code) ?? null;
  }, [clientLocation?.country_code, countries, countryCode]);

  const filteredCountries = useMemo(() => {
    if (query.trim()) {
      return matchCountries(countries, query);
    }
    return filterCountriesByContinent(countries, continent);
  }, [continent, countries, query]);

  const matchingShortcuts = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) {
      return visibleShortcuts;
    }
    return visibleShortcuts.filter(
      (item) => item.label.toLowerCase().includes(q) || item.keywords.some((kw) => kw.toLowerCase().includes(q))
    );
  }, [query, visibleShortcuts]);

  function handleShortcutClick(item: DestinationShortcut) {
    onPick({
      countryCode: item.countryCode,
      provinceCode: item.provinceCode ?? "",
      cityCode: item.cityCode ?? ""
    });
  }

  return (
    <div className="grid gap-3.5">
      {detectedCountry ? (
        <button
          type="button"
          onClick={() => onPick({ countryCode: detectedCountry.code, provinceCode: "", cityCode: "" })}
          className="flex items-center justify-between gap-2 rounded-xl border border-primary/25 bg-accent/65 px-3 py-2 text-left text-xs transition-colors hover:bg-accent"
        >
          <span className="flex items-center gap-2 font-medium text-foreground">
            <Compass className="size-3.5 shrink-0 text-primary" aria-hidden="true" />
            <span>检测到当前位于 {detectedCountry.name}</span>
          </span>
          <span className="shrink-0 font-semibold text-primary">一键切换</span>
        </button>
      ) : null}

      <div className="relative">
        <Search
          className="pointer-events-none absolute top-1/2 left-3 size-3.5 -translate-y-1/2 text-muted-foreground"
          aria-hidden="true"
        />
        <input
          type="search"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          placeholder="搜索国家或地区（中文 / English / JP / US）..."
          aria-label="搜索国家或地区"
          className="h-9 w-full rounded-xl border bg-background/70 pr-8 pl-8.5 text-xs text-foreground outline-none transition focus:border-primary/60 focus:ring-2 focus:ring-primary/15 [&::-webkit-search-cancel-button]:hidden"
        />
        {query ? (
          <button
            type="button"
            onClick={() => setQuery("")}
            aria-label="清空国家搜索"
            className="absolute top-1/2 right-2 inline-flex size-5 -translate-y-1/2 items-center justify-center rounded-full text-muted-foreground hover:bg-muted hover:text-foreground"
          >
            <X className="size-3" aria-hidden="true" />
          </button>
        ) : null}
      </div>

      {matchingShortcuts.length > 0 ? (
        <div className="grid gap-1.5">
          <div className="flex items-center gap-1.5 text-[11px] font-medium text-muted-foreground">
            <MapPin className="size-3 text-primary" aria-hidden="true" />
            <span>热门音游目的地直达</span>
          </div>
          <div className="flex flex-wrap gap-1.5">
            {matchingShortcuts.map((item) => (
              <button
                key={item.id}
                type="button"
                data-testid={`destination-shortcut-${item.id}`}
                onClick={() => handleShortcutClick(item)}
                className="inline-flex items-center gap-1 rounded-full border bg-background/70 px-2.5 py-1 text-xs font-medium text-foreground transition-colors hover:border-primary/45 hover:bg-accent/70"
              >
                <span>{item.label}</span>
              </button>
            ))}
          </div>
        </div>
      ) : null}

      <div className="grid gap-2 border-t pt-3">
        {!query.trim() && (visibleTabs.length > 1 || countries.length > 1) ? (
          <div className="flex flex-wrap items-center justify-between gap-1.5">
            <div className="flex flex-wrap items-center gap-1">
              {visibleTabs.map((tab) => (
                <button
                  key={tab.key}
                  type="button"
                  onClick={() => setContinent(tab.key)}
                  className={cn(
                    "rounded-lg px-2.5 py-1 text-xs font-medium transition-colors",
                    continent === tab.key
                      ? "bg-accent text-accent-foreground ring-1 ring-primary/30"
                      : "text-muted-foreground hover:bg-muted hover:text-foreground"
                  )}
                >
                  {tab.label}
                </button>
              ))}
            </div>
            {countries.length > 1 ? (
              <button
                type="button"
                data-testid="destination-country-ALL"
                onClick={() => onPick({ countryCode: "", provinceCode: "", cityCode: "" })}
                className={cn(
                  "inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-xs font-medium transition-colors",
                  countryCode === ""
                    ? "border-primary bg-accent text-primary"
                    : "bg-background/60 text-muted-foreground hover:border-primary/40 hover:text-foreground"
                )}
              >
                <Globe2 className="size-3 shrink-0 text-primary" aria-hidden="true" />
                <span>全球全部</span>
              </button>
            ) : null}
          </div>
        ) : null}

        <div className="grid max-h-64 grid-cols-2 gap-1.5 overflow-y-auto pr-0.5 sm:grid-cols-3">
          {filteredCountries.map((item) => {
            const active = countryCode === item.code.toUpperCase();
            return (
              <button
                key={item.code}
                type="button"
                data-testid={`destination-country-${item.code.toUpperCase()}`}
                onClick={() => onPick({ countryCode: item.code.toUpperCase(), provinceCode: "", cityCode: "" })}
                className={cn(
                  "flex items-center justify-between gap-1.5 rounded-xl border px-3 py-2 text-left text-xs transition-colors",
                  active
                    ? "border-primary bg-accent text-primary font-semibold"
                    : "bg-background/60 text-foreground hover:border-primary/40 hover:bg-accent/45"
                )}
              >
                <span className="truncate">{item.name}</span>
                {item.count > 0 ? (
                  <span className="shrink-0 text-[10px] font-normal text-muted-foreground">
                    {item.count}
                  </span>
                ) : null}
              </button>
            );
          })}

          {filteredCountries.length === 0 ? (
            <p className="col-span-full py-6 text-center text-xs text-muted-foreground">
              未找到匹配“{query}”的国家或地区
            </p>
          ) : null}
        </div>
      </div>
    </div>
  );
}

export function ArcadeDestinationPicker({
  countries,
  countryCode,
  activeLocationSummary,
  clientLocation,
  disabled = false,
  onSelect
}: ArcadeDestinationPickerProps) {
  const wide = useMediaQuery("(min-width: 1024px)");
  const [open, setOpen] = useState(false);
  const containerRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!open || !wide) {
      return;
    }
    function handlePointerDown(event: PointerEvent) {
      if (!containerRef.current?.contains(event.target as Node)) {
        setOpen(false);
      }
    }
    function handleKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") {
        setOpen(false);
      }
    }
    document.addEventListener("pointerdown", handlePointerDown);
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("pointerdown", handlePointerDown);
      document.removeEventListener("keydown", handleKeyDown);
    };
  }, [open, wide]);

  const capsuleLabel = activeLocationSummary || (countryCode ? getCountryDisplayName(countryCode, countries) : "全球");
  const isCustomCountry = Boolean(countryCode && countryCode !== DEFAULT_COUNTRY_CODE);

  function handlePick(selection: DestinationSelection) {
    setOpen(false);
    onSelect(selection);
  }

  return (
    <div ref={containerRef} className="relative shrink-0">
      <button
        type="button"
        disabled={disabled}
        aria-expanded={open}
        aria-haspopup="dialog"
        data-testid="arcade-destination-trigger"
        onClick={() => setOpen((prev) => !prev)}
        className={cn(
          "inline-flex h-9 max-w-36 items-center gap-1.5 rounded-xl border border-transparent bg-muted/75 px-2.5 text-xs font-medium text-foreground transition-colors sm:max-w-44 sm:px-3",
          "hover:border-primary/35 hover:bg-accent/70 focus-visible:outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50 disabled:opacity-60",
          (open || isCustomCountry) && "border-primary/30 bg-accent/80 text-primary"
        )}
      >
        <Globe2 className="size-3.5 shrink-0 text-primary" aria-hidden="true" />
        <span className="truncate">{capsuleLabel}</span>
        <ChevronDown
          className={cn("size-3.5 shrink-0 opacity-70 transition-transform", open && "rotate-180")}
          aria-hidden="true"
        />
      </button>

      {wide && open ? (
        <div
          role="dialog"
          aria-label="选择国家或目的地"
          data-testid="arcade-destination-popover"
          className="absolute top-[calc(100%+0.65rem)] left-0 z-30 w-[min(560px,calc(100vw-2rem))] rounded-2xl border bg-popover p-4 shadow-xl"
        >
          <div className="mb-3 flex items-center justify-between gap-2">
            <div>
              <h3 className="text-sm font-semibold text-foreground">选择国家 / 目的地</h3>
              <p className="text-[11px] text-muted-foreground">
                {countries.length > 0
                  ? `覆盖全球 ${countries.length} 个有记录的国家与地区`
                  : "选择国家或地区检索音游机厅"}
              </p>
            </div>
            <button
              type="button"
              onClick={() => setOpen(false)}
              aria-label="关闭目的地选择"
              className="inline-flex size-7 items-center justify-center rounded-lg text-muted-foreground hover:bg-muted hover:text-foreground"
            >
              <X className="size-4" aria-hidden="true" />
            </button>
          </div>
          <DestinationPickerBody
            countries={countries}
            countryCode={countryCode}
            clientLocation={clientLocation}
            onPick={handlePick}
          />
        </div>
      ) : null}

      {!wide ? (
        <Sheet open={open} onOpenChange={setOpen}>
          <SheetContent
            side="bottom"
            data-testid="arcade-destination-sheet"
            className="flex h-[min(84dvh,640px)] flex-col gap-0 overflow-hidden rounded-t-2xl bg-popover p-0 pb-[var(--safe-bottom)] data-[state=open]:duration-300"
          >
            <div className="flex shrink-0 justify-center pt-2.5 pb-1">
              <span className="h-1 w-10 rounded-full bg-border" aria-hidden="true" />
            </div>
            <SheetHeader className="shrink-0 border-b px-5 pt-1 pb-3 pr-12 text-left">
              <SheetTitle className="flex items-center gap-2 text-base">
                <Globe2 className="size-4 text-primary" aria-hidden="true" />
                选择国家 / 目的地
              </SheetTitle>
              <SheetDescription className="text-xs">
                快速切换国家或直达热门音游巡礼城市
              </SheetDescription>
            </SheetHeader>
            <div className="min-h-0 flex-1 overflow-y-auto px-5 py-4">
              <DestinationPickerBody
                countries={countries}
                countryCode={countryCode}
                clientLocation={clientLocation}
                onPick={handlePick}
              />
            </div>
          </SheetContent>
        </Sheet>
      ) : null}
    </div>
  );
}
