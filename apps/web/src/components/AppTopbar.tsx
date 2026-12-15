import { useCallback, useEffect, useRef, useState } from "react";
import { Check, ChevronLeft, Menu, Share2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { getArcadeRegionParts } from "@/lib/arcade/browserUtils";
import { copyTextToClipboard } from "@/lib/clipboard";
import { shopIdOf } from "@/lib/arcade/shopId";
import { formatTimeLabel } from "@/lib/session/sse/chatStream";
import { useAppStore } from "@/stores/appStore";
import { useArcadeBrowserStore } from "@/stores/arcadeBrowserStore";
import { useSessionStore } from "@/stores/sessionStore";

export function AppTopbar() {
  const route = useAppStore((state) => state.route);
  const sessions = useSessionStore((state) => state.sessions);
  const activeSessionId = useSessionStore((state) => state.activeSessionId);
  const toggleSidebar = useAppStore((state) => state.toggleSidebar);
  const setViewMode = useAppStore((state) => state.setViewMode);
  const arcadeDetail = useArcadeBrowserStore((state) => state.detail);
  const previewArcade = useArcadeBrowserStore((state) => state.previewArcade);
  const pagedItems = useArcadeBrowserStore((state) => state.paged.items);
  const activeSession = sessions.find((session) => session.session_id === activeSessionId) ?? null;

  const [linkCopied, setLinkCopied] = useState(false);
  const copyTimerRef = useRef<number | null>(null);

  useEffect(() => {
    return () => {
      if (copyTimerRef.current !== null) {
        window.clearTimeout(copyTimerRef.current);
      }
    };
  }, []);

  const handleShareLink = useCallback(async () => {
    const shareUrl =
      route.view === "arcade_detail" && route.shopId !== null
        ? `${window.location.origin}/arcade/${encodeURIComponent(String(route.shopId))}`
        : `${window.location.origin}${window.location.pathname}`;
    const ok = await copyTextToClipboard(shareUrl);
    if (!ok) {
      return;
    }
    setLinkCopied(true);
    if (copyTimerRef.current !== null) {
      window.clearTimeout(copyTimerRef.current);
    }
    copyTimerRef.current = window.setTimeout(() => {
      setLinkCopied(false);
    }, 2000);
  }, [route]);

  let title = "Agent 对话";
  let subtitle: string | null = null;

  if (route.view === "chat") {
    title = activeSession?.title || "Agent 对话";
    subtitle = activeSession ? `最近更新 ${formatTimeLabel(activeSession.updated_at)}` : null;
  } else if (route.view === "arcades") {
    title = "机厅查找";
  } else {
    const matchedArcade = route.shopId !== null
      ? (shopIdOf(arcadeDetail) === route.shopId ? arcadeDetail : null)
        ?? (shopIdOf(previewArcade) === route.shopId ? previewArcade : null)
        ?? pagedItems.find((item) => shopIdOf(item) === route.shopId)
        ?? null
      : null;
    title = matchedArcade?.name || "机厅详情";
    const region = getArcadeRegionParts(matchedArcade).join(" / ");
    subtitle = region || (route.shopId !== null ? `机厅 #${route.shopId}` : null);
  }

  const isArcadeDetail = route.view === "arcade_detail";
  const showShareLink = isArcadeDetail && route.shopId !== null;

  return (
    <header data-testid="app-topbar" className="flex h-14 shrink-0 items-center gap-3 border-b bg-white/50 px-4 backdrop-blur-md">
      <Button
        type="button"
        variant="outline"
        size="icon"
        className="bg-card lg:hidden"
        aria-label="打开侧边栏"
        onClick={toggleSidebar}
      >
        <Menu aria-hidden="true" />
      </Button>
      {isArcadeDetail ? (
        <Button
          type="button"
          variant="outline"
          size="icon-sm"
          className="rounded-lg bg-card/95"
          aria-label="返回机厅查找"
          title="返回机厅查找"
          onClick={() => setViewMode("arcades")}
          data-testid="arcade-detail-back"
        >
          <ChevronLeft aria-hidden="true" />
        </Button>
      ) : null}
      <div className="min-w-0 flex-1">
        <h1 className="truncate text-base font-semibold">{title}</h1>
        {subtitle ? (
          <p className="truncate text-xs text-muted-foreground">{subtitle}</p>
        ) : null}
      </div>
      {showShareLink ? (
        <Button
          type="button"
          variant="outline"
          size="sm"
          className="shrink-0 rounded-xl bg-card/95 text-xs"
          onClick={() => void handleShareLink()}
          data-testid="arcade-detail-copy-link"
        >
          {linkCopied ? (
            <Check className="size-3.5 text-primary" aria-hidden="true" />
          ) : (
            <Share2 className="size-3.5" aria-hidden="true" />
          )}
          <span>{linkCopied ? "已复制链接" : "分享链接"}</span>
        </Button>
      ) : null}
    </header>
  );
}
