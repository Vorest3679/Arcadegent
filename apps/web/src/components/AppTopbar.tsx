import { Menu } from "lucide-react";
import { Button } from "@/components/ui/button";
import { getArcadeRegionParts } from "@/components/arcade/arcadeBrowserUtils";
import { shopIdOf } from "@/lib/shopId";
import { formatTimeLabel } from "@/lib/sse/chatStream";
import { useAppStore } from "@/stores/appStore";
import { useArcadeBrowserStore } from "@/stores/arcadeBrowserStore";
import { useSessionStore } from "@/stores/sessionStore";

export function AppTopbar() {
  const route = useAppStore((state) => state.route);
  const sessions = useSessionStore((state) => state.sessions);
  const activeSessionId = useSessionStore((state) => state.activeSessionId);
  const toggleSidebar = useAppStore((state) => state.toggleSidebar);
  const arcadeDetail = useArcadeBrowserStore((state) => state.detail);
  const previewArcade = useArcadeBrowserStore((state) => state.previewArcade);
  const pagedItems = useArcadeBrowserStore((state) => state.paged.items);
  const activeSession = sessions.find((session) => session.session_id === activeSessionId) ?? null;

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
      <div className="min-w-0">
        <h1 className="truncate text-base font-semibold">{title}</h1>
        {subtitle ? (
          <p className="truncate text-xs text-muted-foreground">{subtitle}</p>
        ) : null}
      </div>
    </header>
  );
}
