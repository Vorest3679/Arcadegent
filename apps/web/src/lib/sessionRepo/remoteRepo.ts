import {
  cancelChatSession,
  deleteChatSession,
  exportChatSessionMarkdown,
  getChatSession,
  listChatSessions,
  setChatSessionPinned
} from "../../api/sessionApi";
import type { ChatSessionDetail, ChatSessionSummary, SessionStorageMode } from "../../types";
import type {
  PendingRecoveryResult,
  PendingRunRecord,
  SessionRepoChangeEvent,
  SessionRepository,
  SubmitPreparation
} from "./types";

export class RemoteSessionRepository implements SessionRepository {
  readonly mode: SessionStorageMode;

  constructor(mode: Exclude<SessionStorageMode, "client"> = "memory") {
    this.mode = mode;
  }

  listSessions(limit = 60): Promise<ChatSessionSummary[]> {
    return listChatSessions(limit);
  }

  getSession(sessionId: string): Promise<ChatSessionDetail | null> {
    return getChatSession(sessionId);
  }

  deleteSession(sessionId: string): Promise<void> {
    return deleteChatSession(sessionId);
  }

  setSessionPinned(sessionId: string, pinned: boolean): Promise<ChatSessionSummary> {
    return setChatSessionPinned(sessionId, pinned);
  }

  exportMarkdown(sessionId: string): Promise<{ markdown: string; filename: string }> {
    return exportChatSessionMarkdown(sessionId);
  }

  async prepareSubmit(): Promise<SubmitPreparation> {
    return {};
  }

  async recordPendingRun(): Promise<void> {
    // Server-backed modes track active runs on the backend.
  }

  async getPendingRun(): Promise<PendingRunRecord | null> {
    return null;
  }

  async clearPendingRun(): Promise<void> {
    // No-op in server-backed modes.
  }

  commitRunCheckpoint(sessionId: string): Promise<ChatSessionDetail | null> {
    return getChatSession(sessionId);
  }

  async recoverPendingRun(sessionId: string): Promise<PendingRecoveryResult> {
    const detail = await getChatSession(sessionId);
    return { outcome: "committed", detail };
  }

  async markRunInterrupted(): Promise<ChatSessionDetail | null> {
    return null;
  }

  cancelRun(sessionId: string, runId: string): Promise<ChatSessionDetail> {
    return cancelChatSession(sessionId, runId);
  }

  subscribeChanges(_listener: (event: SessionRepoChangeEvent) => void): () => void {
    return () => undefined;
  }
}
