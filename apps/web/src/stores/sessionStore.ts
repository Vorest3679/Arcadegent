import { create } from "zustand";
import type {
  ChatSessionStatus,
  ChatSessionSummary,
  SessionStorageMode,
  ThinkingEffort
} from "../types";
import { resolveUpdater, type Updater } from "./updater";

// Session list and the active session. Its messages live in chatFeedStore,
// the run being followed in runStore. Pin state travels with each summary
// (`pinned_at`), so the store needs no pin-specific fields.
type SessionStore = {
  sessions: ChatSessionSummary[];
  activeSessionId: string | null;
  activeSessionStatus: ChatSessionStatus | null;
  // The session's thinking mode; chat defaults to on (medium effort).
  reasoningEffort: ThinkingEffort;
  // Session-level toggle for the DeepSeek web_fetch tool; defaults to on.
  webFetchEnabled: boolean;
  sessionsLoading: boolean;
  turnsLoading: boolean;
  sending: boolean;
  deletingSessionId: string | null;
  exportingSessionId: string | null;
  storageMode: SessionStorageMode | null;
  setSessions: (sessions: Updater<ChatSessionSummary[]>) => void;
  setActiveSessionId: (sessionId: string | null) => void;
  setActiveSessionStatus: (status: ChatSessionStatus | null) => void;
  setReasoningEffort: (effort: ThinkingEffort) => void;
  setWebFetchEnabled: (enabled: boolean) => void;
  setSessionsLoading: (loading: boolean) => void;
  setTurnsLoading: (loading: boolean) => void;
  setSending: (sending: boolean) => void;
  setDeletingSessionId: (sessionId: string | null) => void;
  setExportingSessionId: (sessionId: string | null) => void;
  setStorageMode: (mode: SessionStorageMode | null) => void;
  resetActiveSessionState: () => void;
};

export const useSessionStore = create<SessionStore>((set) => ({
  sessions: [],
  activeSessionId: null,
  activeSessionStatus: null,
  reasoningEffort: "medium",
  webFetchEnabled: true,
  sessionsLoading: false,
  turnsLoading: false,
  sending: false,
  deletingSessionId: null,
  exportingSessionId: null,
  storageMode: null,
  setSessions: (sessions) => set((state) => ({ sessions: resolveUpdater(sessions, state.sessions) })),
  setActiveSessionId: (activeSessionId) => set({ activeSessionId }),
  setActiveSessionStatus: (activeSessionStatus) => set({ activeSessionStatus }),
  setReasoningEffort: (reasoningEffort) => set({ reasoningEffort }),
  setWebFetchEnabled: (webFetchEnabled) => set({ webFetchEnabled }),
  setSessionsLoading: (sessionsLoading) => set({ sessionsLoading }),
  setTurnsLoading: (turnsLoading) => set({ turnsLoading }),
  setSending: (sending) => set({ sending }),
  setDeletingSessionId: (deletingSessionId) => set({ deletingSessionId }),
  setExportingSessionId: (exportingSessionId) => set({ exportingSessionId }),
  setStorageMode: (storageMode) => set({ storageMode }),
  resetActiveSessionState: () => set({
    activeSessionId: null,
    activeSessionStatus: null,
    reasoningEffort: "medium"
  })
}));
