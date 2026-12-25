import { useEffect } from "react";
import { AppSidebar } from "./components/AppSidebar";
import { AppTopbar } from "./components/AppTopbar";
import { ArcadeBrowser } from "./components/ArcadeBrowser";
import { ArcadeDetailPage } from "./components/arcadedetail/ArcadeDetailPage";
import { StorageNoticeToast } from "./components/StorageNoticeToast";
import { ChatPanel } from "./components/chat/ChatPanel";
import { ChatActionsProvider } from "./contexts/ChatActionsContext";
import { useChatSessionController } from "./hooks/useChatSessionController";
import { readInitialRoute } from "./lib/viewMode";
import { useAppStore } from "./stores/appStore";

export function App() {
  const route = useAppStore((state) => state.route);
  const chat = useChatSessionController();

  useEffect(() => {
    function handlePopState() {
      const nextRoute = readInitialRoute();
      useAppStore.getState().navigate(nextRoute, { syncUrl: false });
      chat.applyRouteFromUrl(nextRoute);
    }

    window.addEventListener("popstate", handlePopState);
    return () => window.removeEventListener("popstate", handlePopState);
  }, []);

  return (
    <ChatActionsProvider actions={chat}>
      <div className="flex h-dvh overflow-hidden pt-[var(--safe-top)] pr-[var(--safe-right)] pl-[var(--safe-left)]">
        <AppSidebar
          onStartNewSession={() => chat.startNewSession()}
          onOpenChatView={chat.openChatView}
          onOpenArcadesView={chat.openArcadesView}
          onSelectSession={chat.selectSession}
          onToggleSessionPin={(sessionId) => void chat.toggleSessionPin(sessionId)}
          onExportSessionMarkdown={(sessionId) => void chat.exportSessionMarkdown(sessionId)}
          onDeleteSession={(sessionId) => void chat.removeSession(sessionId)}
        />

        <main className="flex min-w-0 flex-1 flex-col">
          <AppTopbar />
          <StorageNoticeToast />

          {route.view === "chat" ? (
            <ChatPanel city={chat.currentCity} onSubmit={chat.submitChat} onQuickAsk={chat.quickAsk} />
          ) : route.view === "arcade_detail" ? (
            <ArcadeDetailPage shopId={route.shopId} rawShopId={route.rawShopId} />
          ) : (
            <ArcadeBrowser />
          )}
        </main>
      </div>
    </ChatActionsProvider>
  );
}
