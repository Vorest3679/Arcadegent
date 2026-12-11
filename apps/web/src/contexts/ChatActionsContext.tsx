import { createContext, useContext, type PropsWithChildren } from "react";

// Cross-feature chat commands. Session orchestration stays in
// useChatSessionController; other views consume it through this context
// instead of reaching into session/feed/run stores themselves.
export type ChatActions = {
  // Open the chat view on a new, empty session with the composer prefilled.
  prefillNewSession: (prompt: string) => void;
};

const ChatActionsContext = createContext<ChatActions | null>(null);

type ChatActionsProviderProps = PropsWithChildren<{
  actions: ChatActions;
}>;

export function ChatActionsProvider({ actions, children }: ChatActionsProviderProps) {
  return <ChatActionsContext.Provider value={actions}>{children}</ChatActionsContext.Provider>;
}

export function useChatActions(): ChatActions {
  const actions = useContext(ChatActionsContext);
  if (!actions) {
    throw new Error("useChatActions must be used within ChatActionsProvider");
  }
  return actions;
}
