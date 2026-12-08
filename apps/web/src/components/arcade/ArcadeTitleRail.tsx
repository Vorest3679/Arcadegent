import { LayoutGrid } from "lucide-react";
import { cn } from "@/lib/utils";
import { ArcadeTitleIcon } from "./ArcadeTitleIcon";
import { POPULAR_ARCADE_TITLES } from "./titleOptions";

type ArcadeTitleRailProps = {
  selectedTitle: string;
  disabled?: boolean;
  onSelectTitle: (titleName: string) => void;
};

export function ArcadeTitleRail({
  selectedTitle,
  disabled = false,
  onSelectTitle
}: ArcadeTitleRailProps) {
  const isCustomSelected = Boolean(
    selectedTitle && !(POPULAR_ARCADE_TITLES as readonly string[]).includes(selectedTitle)
  );

  return (
    <div
      className="flex min-w-0 flex-wrap items-center gap-2"
      data-testid="arcade-title-rail"
    >
      <button
        type="button"
        disabled={disabled}
        aria-pressed={selectedTitle === ""}
        onClick={() => onSelectTitle("")}
        className={cn(
          "inline-flex h-8.5 items-center gap-1.5 rounded-full border px-3 text-xs font-medium transition-all",
          "focus-visible:outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50 disabled:opacity-60",
          selectedTitle === ""
            ? "border-primary bg-primary text-primary-foreground shadow-xs"
            : "bg-card/90 text-foreground hover:border-primary/40 hover:bg-accent/50"
        )}
      >
        <LayoutGrid className="size-3.5" aria-hidden="true" />
        <span>全部游戏种类</span>
      </button>

      {isCustomSelected ? (
        <button
          type="button"
          disabled={disabled}
          aria-pressed
          onClick={() => onSelectTitle("")}
          className="inline-flex h-8.5 items-center gap-1.5 rounded-full border border-primary bg-primary pr-3 pl-2 text-xs font-medium text-primary-foreground shadow-xs transition-all focus-visible:outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50"
        >
          <ArcadeTitleIcon titleName={selectedTitle} size="xs" fallbackStyle="tile" />
          <span>{selectedTitle}</span>
        </button>
      ) : null}

      {POPULAR_ARCADE_TITLES.map((title) => {
        const active = selectedTitle === title;
        return (
          <button
            key={title}
            type="button"
            disabled={disabled}
            aria-pressed={active}
            onClick={() => onSelectTitle(active ? "" : title)}
            className={cn(
              "inline-flex h-8.5 items-center gap-1.5 rounded-full border pr-3 pl-2 text-xs font-medium transition-all",
              "focus-visible:outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50 disabled:opacity-60",
              active
                ? "border-primary bg-primary text-primary-foreground shadow-xs"
                : "bg-card/90 text-foreground hover:border-primary/40 hover:bg-accent/50"
            )}
          >
            <ArcadeTitleIcon titleName={title} size="xs" fallbackStyle="tile" />
            <span>{title}</span>
          </button>
        );
      })}
    </div>
  );
}
