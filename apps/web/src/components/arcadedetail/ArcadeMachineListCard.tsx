import { useEffect, useMemo, useState } from "react";
import { Loader2, Search } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Card } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import type { ArcadeDetail } from "@/types";
import { ArcadeTitleIcon } from "../arcade/ArcadeTitleIcon";

type ArcadeMachineListCardProps = {
  shopId: number | null;
  detail: ArcadeDetail | null;
  totalMachines: number | null;
};

export function ArcadeMachineListCard({
  shopId,
  detail,
  totalMachines
}: ArcadeMachineListCardProps) {
  const [machineFilter, setMachineFilter] = useState("");

  useEffect(() => {
    setMachineFilter("");
  }, [shopId]);

  const filteredArcades = useMemo(() => {
    if (!detail?.arcades) {
      return [];
    }
    const q = machineFilter.trim().toLowerCase();
    if (!q) {
      return detail.arcades;
    }
    return detail.arcades.filter((item) => {
      const name = (item.title_name ?? "").toLowerCase();
      const version = (item.version ?? "").toLowerCase();
      const note = (item.comment ?? "").toLowerCase();
      return name.includes(q) || version.includes(q) || note.includes(q);
    });
  }, [detail?.arcades, machineFilter]);

  return (
    <Card className="gap-4 rounded-2xl p-4 sm:p-5">
      {detail ? (
        <>
          <div className="flex flex-wrap items-center justify-between gap-2.5">
            <div className="flex items-center gap-2">
              <h3 className="text-base font-semibold">
                机台信息（{detail.arcades.length}）
              </h3>
              {totalMachines ? (
                <Badge variant="secondary" className="bg-accent text-primary">
                  共 {totalMachines} 台
                </Badge>
              ) : null}
            </div>

            {detail.arcades.length >= 6 ? (
              <div className="relative w-full sm:w-52">
                <Search
                  className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-muted-foreground"
                  aria-hidden="true"
                />
                <Input
                  value={machineFilter}
                  onChange={(event) => setMachineFilter(event.target.value)}
                  placeholder="筛选店内游戏种类..."
                  aria-label="筛选店内游戏种类"
                  className="h-8 rounded-lg bg-background/60 pl-8 text-xs"
                />
              </div>
            ) : null}
          </div>

          {detail.arcades.length > 0 ? (
            filteredArcades.length > 0 ? (
              <ul className="grid gap-2.5 sm:grid-cols-2" data-testid="arcade-title-list">
                {filteredArcades.map((item, idx) => (
                  <li
                    key={`${item.title_id ?? "title"}-${idx}`}
                    className="flex items-start gap-3 rounded-xl border bg-background/45 p-3.5 text-sm transition-colors hover:border-primary/35 hover:bg-card"
                  >
                    <ArcadeTitleIcon
                      titleName={item.title_name}
                      size="lg"
                      fallbackStyle="tile"
                    />
                    <div className="min-w-0 flex-1 grid gap-1.5">
                      <div className="flex items-start justify-between gap-2">
                        <b className="leading-snug font-semibold text-foreground">
                          {item.title_name || "未知游戏种类"}
                        </b>
                        {typeof item.quantity === "number" && item.quantity > 0 ? (
                          <span className="shrink-0 rounded-full bg-accent px-2 py-0.5 text-[11px] font-semibold text-primary">
                            ×{item.quantity}
                          </span>
                        ) : null}
                      </div>
                      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
                        <span>数量：{item.quantity ?? "-"}</span>
                        <span>版本：{item.version || "-"}</span>
                        {item.coin != null && String(item.coin).trim() !== "" ? (
                          <span className="break-words">币数：{item.coin}</span>
                        ) : null}
                        {item.eacoin != null && String(item.eacoin).trim() !== "" ? (
                          <span>EA币：{item.eacoin}</span>
                        ) : null}
                      </div>
                      {item.comment ? (
                        <p className="rounded-lg bg-muted/70 px-2.5 py-1.5 text-xs leading-relaxed break-words text-muted-foreground">
                          {item.comment}
                        </p>
                      ) : null}
                    </div>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="rounded-xl border border-dashed py-6 text-center text-sm text-muted-foreground">
                没有匹配“{machineFilter}”的机台记录。
              </p>
            )
          ) : (
            <p className="rounded-xl border border-dashed bg-muted/30 py-8 text-center text-sm text-muted-foreground">
              暂无机台登记信息。
            </p>
          )}
        </>
      ) : (
        <div className="flex items-center gap-2 py-6 text-sm text-muted-foreground">
          <Loader2 className="size-4 animate-spin text-primary" aria-hidden="true" />
          正在加载详细机台信息...
        </div>
      )}
    </Card>
  );
}
