import { Clock, Info, MapPin, TrainFront } from "lucide-react";
import { Card } from "@/components/ui/card";
import type { ArcadeDetail, ArcadeSummary } from "@/types";

type ArcadeVisitInfoSectionProps = {
  arcade: ArcadeSummary;
  detail: ArcadeDetail | null;
  mapped: boolean;
  openingHours: string[];
  commentMarkup: string | null;
};

export function ArcadeVisitInfoSection({
  arcade,
  detail,
  mapped,
  openingHours,
  commentMarkup
}: ArcadeVisitInfoSectionProps) {
  const hasAddress = Boolean(arcade.address?.trim());
  const hasTransport = Boolean(arcade.transport?.trim());
  // Nearcade shops never provide a separate transit guide field; omit empty placeholder noise.
  const showTransport = hasTransport || arcade.source !== "nearcade";
  const hasComment = Boolean(commentMarkup || detail?.comment?.trim());

  return (
    <>
      <Card className="gap-4 rounded-2xl p-4 sm:p-5">
        <h3 className="text-base font-semibold">到店与营业信息</h3>

        <div className="grid gap-3.5 text-sm">
          <div className="flex items-start gap-3">
            <span className="mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-xl bg-accent/70 text-primary">
              <MapPin className="size-4" aria-hidden="true" />
            </span>
            <div className="min-w-0 flex-1 grid gap-0.5">
              <span className="text-xs font-medium text-muted-foreground">详细地址</span>
              <p className="min-w-0 whitespace-pre-line break-words text-foreground">
                {hasAddress
                  ? arcade.address
                  : mapped
                    ? "已精确标注地图位置，请查看右侧定位与导航"
                    : "暂无地址"}
              </p>
            </div>
          </div>

          {showTransport ? (
            <div className="flex items-start gap-3 border-t pt-3.5">
              <span className="mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-xl bg-accent/70 text-primary">
                <TrainFront className="size-4" aria-hidden="true" />
              </span>
              <div className="min-w-0 flex-1 grid gap-0.5">
                <span className="text-xs font-medium text-muted-foreground">交通方式</span>
                <p className="min-w-0 break-words leading-relaxed text-foreground/90">
                  {arcade.transport || "暂无交通信息"}
                </p>
              </div>
            </div>
          ) : null}

          {openingHours.length > 0 ? (
            <div className="flex items-start gap-3 border-t pt-3.5">
              <span className="mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-xl bg-accent/70 text-primary">
                <Clock className="size-4" aria-hidden="true" />
              </span>
              <div className="min-w-0 flex-1 grid gap-0.5">
                <span className="text-xs font-medium text-muted-foreground">营业时间</span>
                <p className="min-w-0 break-words text-foreground/90" data-testid="arcade-opening-hours">
                  营业时间：{openingHours.join("；")}
                </p>
              </div>
            </div>
          ) : null}
        </div>
      </Card>

      {detail && hasComment ? (
        <Card
          className="gap-2.5 rounded-2xl border-highlight/30 bg-highlight-soft/55 p-4 sm:p-5"
          data-testid="arcade-detail-comment"
        >
          <div className="flex items-center gap-2 text-sm font-semibold text-highlight-foreground">
            <Info className="size-4 shrink-0" aria-hidden="true" />
            <span>玩家备注与公告</span>
          </div>
          {commentMarkup ? (
            <div
              className="min-w-0 text-sm leading-relaxed break-words text-foreground [&_a]:font-medium [&_a]:text-primary [&_a]:underline [&_a]:underline-offset-2"
              data-testid="arcade-detail-comment-html"
              dangerouslySetInnerHTML={{ __html: commentMarkup }}
            />
          ) : (
            <p className="min-w-0 text-sm leading-relaxed whitespace-pre-wrap break-words text-foreground/90">
              {detail.comment}
            </p>
          )}
        </Card>
      ) : null}
    </>
  );
}
