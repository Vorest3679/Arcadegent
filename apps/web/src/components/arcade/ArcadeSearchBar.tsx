import { type FormEvent, type KeyboardEvent, useEffect, useId, useMemo, useRef, useState } from "react";
import { Clock, CornerDownLeft, Globe2, Loader2, Search, Sparkles, Trash2, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  matchCountries,
  matchDestinationShortcuts
} from "@/lib/arcade/regions";
import { cn } from "@/lib/utils";
import type { ClientLocationContext, CountryItem } from "@/types";
import { ArcadeDestinationPicker } from "./ArcadeDestinationPicker";
import { ArcadeTitleIcon } from "./ArcadeTitleIcon";
import { ARCADE_TITLE_OPTIONS } from "./titleOptions";

const TITLE_SEARCH_ALIASES: Record<string, string[]> = {
  "maimai DX": ["舞萌", "舞萌dx", "mai", "maimai", "洗衣机", "maimaiでらっくす"],
  maimai: ["舞萌", "旧框"],
  CHUNITHM: ["中二", "中二节奏", "chuni"],
  "SOUND VOLTEX": ["sdvx", "音律炫动", "黑胶"],
  "beatmania IIDX": ["iidx", "二寺", "beatmania"],
  音击: ["ongeki", "音击手台", "オンゲキ"],
  太鼓之达人: ["taiko", "太鼓", "太鼓の達人", "鼓"],
  DanceDanceRevolution: ["ddr", "跳舞机", "dance", "dancing"],
  GITADORA: ["吉他", "鼓", "drummania", "guitarfreaks", "gd"],
  舞立方EVO: ["舞立方", "dance3"],
  WACCA: ["华卡", "华卡音舞"],
  jubeat: ["乐动魔方", "ubeat"],
  "PUMP IT UP": ["piu", "泵动巅峰", "跳舞机"],
  "GROOVE COASTER": ["gc", "音炫轨道"],
  "Project DIVA Arcade": ["初音", "miku", "diva"],
  ノスタルジア: ["nostalgia", "钢琴", "诺斯"],
  湾岸MIDNIGHT: ["湾岸", "wangan"],
  头文字D: ["initial d", "头d"]
};

function matchTitleSuggestions(query: string): string[] {
  const normalized = query.trim().toLowerCase();
  if (!normalized) {
    return [];
  }
  const results: string[] = [];
  for (const title of ARCADE_TITLE_OPTIONS) {
    const lowerTitle = title.toLowerCase();
    const aliases = TITLE_SEARCH_ALIASES[title] ?? [];
    if (lowerTitle.includes(normalized) || aliases.some((alias) => alias.includes(normalized))) {
      results.push(title);
    }
    if (results.length >= 5) {
      break;
    }
  }
  return results;
}

type ArcadeSearchBarProps = {
  value: string;
  loading: boolean;
  recentSearches: string[];
  activeTitleName: string;
  countries: CountryItem[];
  countryCode: string;
  activeLocationSummary: string;
  clientLocation: ClientLocationContext | null;
  onChange: (value: string) => void;
  onSubmit: (event: FormEvent) => Promise<void>;
  onSelectRecent: (query: string) => void;
  onDeleteRecent: (query: string) => void;
  onClearRecent: () => void;
  onSelectTitleSuggestion: (titleName: string) => void;
  onSelectDestination: (selection: { countryCode: string; provinceCode?: string; cityCode?: string }) => void;
};

export function ArcadeSearchBar({
  value,
  loading,
  recentSearches,
  activeTitleName,
  countries,
  countryCode,
  activeLocationSummary,
  clientLocation,
  onChange,
  onSubmit,
  onSelectRecent,
  onDeleteRecent,
  onClearRecent,
  onSelectTitleSuggestion,
  onSelectDestination
}: ArcadeSearchBarProps) {
  const inputId = useId();
  const containerRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const [open, setOpen] = useState(false);

  const trimmed = value.trim();
  const titleSuggestions = useMemo(() => matchTitleSuggestions(trimmed), [trimmed]);
  const countrySuggestions = useMemo(
    () => (trimmed ? matchCountries(countries, trimmed).slice(0, 3) : []),
    [countries, trimmed]
  );
  const shortcutSuggestions = useMemo(
    () => (trimmed ? matchDestinationShortcuts(trimmed) : []),
    [trimmed]
  );
  const matchingRecent = useMemo(() => {
    if (!trimmed) {
      return recentSearches;
    }
    const lower = trimmed.toLowerCase();
    return recentSearches.filter((item) => item.toLowerCase().includes(lower));
  }, [recentSearches, trimmed]);

  useEffect(() => {
    if (!open) {
      return;
    }
    function handlePointerDown(event: PointerEvent) {
      if (!containerRef.current?.contains(event.target as Node)) {
        setOpen(false);
      }
    }
    document.addEventListener("pointerdown", handlePointerDown);
    return () => document.removeEventListener("pointerdown", handlePointerDown);
  }, [open]);

  function handleFormSubmit(event: FormEvent) {
    setOpen(false);
    void onSubmit(event);
  }

  function handleKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === "Escape") {
      setOpen(false);
      event.currentTarget.blur();
    }
  }

  const showDropdown = open && (Boolean(trimmed) || recentSearches.length > 0);

  return (
    <div ref={containerRef} className="relative z-20">
      <form
        onSubmit={handleFormSubmit}
        role="search"
        aria-label="搜索机厅"
        className={cn(
          "flex items-center gap-1.5 rounded-2xl border bg-card/95 p-1.5 shadow-sm backdrop-blur-sm transition-all",
          "focus-within:border-primary/60 focus-within:ring-[3px] focus-within:ring-primary/15"
        )}
      >
        <ArcadeDestinationPicker
          countries={countries}
          countryCode={countryCode}
          activeLocationSummary={activeLocationSummary}
          clientLocation={clientLocation}
          disabled={loading}
          onSelect={(selection) => {
            setOpen(false);
            onSelectDestination(selection);
          }}
        />

        <span className="h-5 w-px shrink-0 bg-border/80" aria-hidden="true" />

        <label htmlFor={inputId} className="sr-only">机厅名称</label>
        <div className="flex min-w-0 flex-1 items-center gap-2 pl-1.5">
          <Search className="hidden size-4 shrink-0 text-muted-foreground sm:block" aria-hidden="true" />
          <input
            ref={inputRef}
            id={inputId}
            type="search"
            value={value}
            autoComplete="off"
            placeholder="搜索机厅名、商场、城市或拼音..."
            onFocus={() => setOpen(true)}
            onChange={(event) => {
              onChange(event.target.value);
              setOpen(true);
            }}
            onKeyDown={handleKeyDown}
            className="h-9 w-full min-w-0 bg-transparent text-sm text-foreground outline-none placeholder:text-muted-foreground/80 [&::-webkit-search-cancel-button]:hidden"
          />
          {value ? (
            <button
              type="button"
              onClick={() => {
                onChange("");
                inputRef.current?.focus();
              }}
              aria-label="清空搜索词"
              className="inline-flex size-7 shrink-0 items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
            >
              <X className="size-3.5" aria-hidden="true" />
            </button>
          ) : null}
        </div>

        <Button
          type="submit"
          disabled={loading}
          className="h-9 rounded-xl px-3.5 sm:px-5"
        >
          {loading ? <Loader2 className="animate-spin" aria-hidden="true" /> : <Search aria-hidden="true" />}
          <span>{loading ? "检索中..." : "检索"}</span>
        </Button>
      </form>

      {showDropdown ? (
        <div
          data-testid="arcade-search-popover"
          className="absolute inset-x-0 top-[calc(100%+0.5rem)] overflow-hidden rounded-2xl border bg-popover p-3.5 shadow-xl"
        >
          {trimmed ? (
            <div className="grid gap-3">
              <button
                type="button"
                onClick={() => {
                  setOpen(false);
                  onSelectRecent(trimmed);
                }}
                className="flex w-full items-center justify-between gap-2 rounded-xl px-3 py-2 text-left text-sm transition-colors hover:bg-accent/70"
              >
                <span className="flex min-w-0 items-center gap-2">
                  <Search className="size-4 shrink-0 text-primary" aria-hidden="true" />
                  <span className="truncate">
                    按机厅名称搜索 <b className="font-semibold text-foreground">“{trimmed}”</b>
                  </span>
                </span>
                <span className="inline-flex shrink-0 items-center gap-1 rounded-md bg-muted px-1.5 py-0.5 text-[11px] text-muted-foreground">
                  <CornerDownLeft className="size-3" aria-hidden="true" />
                  回车
                </span>
              </button>

              {countrySuggestions.length > 0 || shortcutSuggestions.length > 0 ? (
                <div className="grid gap-1.5 border-t pt-2.5">
                  <div className="flex items-center gap-1.5 px-2 text-xs font-medium text-muted-foreground">
                    <Globe2 className="size-3.5 text-primary" aria-hidden="true" />
                    <span>按国家 / 地区直达</span>
                  </div>
                  <div className="flex flex-wrap gap-1.5 px-1">
                    {shortcutSuggestions.map((shortcut) => (
                      <button
                        key={shortcut.id}
                        type="button"
                        onClick={() => {
                          setOpen(false);
                          onChange("");
                          onSelectDestination({
                            countryCode: shortcut.countryCode,
                            provinceCode: shortcut.provinceCode ?? "",
                            cityCode: shortcut.cityCode ?? ""
                          });
                        }}
                        className="inline-flex items-center gap-1.5 rounded-xl border bg-card px-2.5 py-1.5 text-xs font-medium text-foreground transition-colors hover:border-primary/45 hover:bg-accent/60"
                      >
                        <span>{shortcut.label}</span>
                      </button>
                    ))}
                    {countrySuggestions.map((item) => (
                      <button
                        key={item.code}
                        type="button"
                        onClick={() => {
                          setOpen(false);
                          onChange("");
                          onSelectDestination({
                            countryCode: item.code.toUpperCase(),
                            provinceCode: "",
                            cityCode: ""
                          });
                        }}
                        className="inline-flex items-center gap-1.5 rounded-xl border bg-card px-2.5 py-1.5 text-xs font-medium text-foreground transition-colors hover:border-primary/45 hover:bg-accent/60"
                      >
                        <span>{item.name}</span>
                        {item.count > 0 ? (
                          <span className="text-[11px] text-muted-foreground">{item.count}</span>
                        ) : null}
                      </button>
                    ))}
                  </div>
                </div>
              ) : null}

              {titleSuggestions.length > 0 ? (
                <div className="grid gap-1.5 border-t pt-2.5">
                  <div className="flex items-center gap-1.5 px-2 text-xs font-medium text-muted-foreground">
                    <Sparkles className="size-3.5 text-primary" aria-hidden="true" />
                    <span>按游戏种类筛选</span>
                  </div>
                  <div className="flex flex-wrap gap-1.5 px-1">
                    {titleSuggestions.map((title) => (
                      <button
                        key={title}
                        type="button"
                        onClick={() => {
                          setOpen(false);
                          onSelectTitleSuggestion(title);
                        }}
                        className={cn(
                          "inline-flex items-center gap-2 rounded-xl border px-2.5 py-1.5 text-xs font-medium transition-colors hover:border-primary/40 hover:bg-accent/60",
                          activeTitleName === title ? "border-primary bg-accent text-primary" : "bg-card text-foreground"
                        )}
                      >
                        <ArcadeTitleIcon titleName={title} size="xs" fallbackStyle="tile" />
                        <span>{title}</span>
                      </button>
                    ))}
                  </div>
                </div>
              ) : null}

              {matchingRecent.length > 0 ? (
                <div className="grid gap-1 border-t pt-2.5">
                  <span className="px-2 text-xs font-medium text-muted-foreground">相关搜索记录</span>
                  <ul className="grid gap-0.5">
                    {matchingRecent.map((item) => (
                      <li key={item} className="flex items-center gap-1 rounded-lg hover:bg-accent/50">
                        <button
                          type="button"
                          onClick={() => {
                            setOpen(false);
                            onSelectRecent(item);
                          }}
                          className="flex min-w-0 flex-1 items-center gap-2 px-2.5 py-1.5 text-left text-sm"
                        >
                          <Clock className="size-3.5 shrink-0 text-muted-foreground" aria-hidden="true" />
                          <span className="truncate">{item}</span>
                        </button>
                        <button
                          type="button"
                          onClick={() => onDeleteRecent(item)}
                          aria-label={`删除搜索记录：${item}`}
                          className="mr-1 inline-flex size-7 shrink-0 items-center justify-center rounded-md text-muted-foreground hover:bg-muted hover:text-foreground"
                        >
                          <X className="size-3.5" aria-hidden="true" />
                        </button>
                      </li>
                    ))}
                  </ul>
                </div>
              ) : null}
            </div>
          ) : (
            <div className="grid gap-1.5" data-testid="arcade-recent-searches">
              <div className="flex items-center justify-between px-1">
                <span className="text-xs font-medium text-muted-foreground">最近搜索</span>
                <button
                  type="button"
                  onClick={onClearRecent}
                  className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-xs text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
                >
                  <Trash2 className="size-3" aria-hidden="true" />
                  清空
                </button>
              </div>
              <div className="flex flex-wrap gap-1.5">
                {recentSearches.map((item) => (
                  <div
                    key={item}
                    className="inline-flex max-w-full items-center overflow-hidden rounded-full border bg-muted/60 text-xs transition-colors hover:border-primary/40 hover:bg-accent/60"
                  >
                    <button
                      type="button"
                      onClick={() => {
                        setOpen(false);
                        onSelectRecent(item);
                      }}
                      className="inline-flex min-w-0 items-center gap-1.5 py-1 pr-1.5 pl-2.5 text-foreground"
                    >
                      <Clock className="size-3 shrink-0 text-muted-foreground" aria-hidden="true" />
                      <span className="max-w-44 truncate">{item}</span>
                    </button>
                    <button
                      type="button"
                      onClick={() => onDeleteRecent(item)}
                      aria-label={`删除搜索记录：${item}`}
                      className="inline-flex size-6 shrink-0 items-center justify-center text-muted-foreground hover:bg-muted hover:text-foreground"
                    >
                      <X className="size-3" aria-hidden="true" />
                    </button>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      ) : null}
    </div>
  );
}
