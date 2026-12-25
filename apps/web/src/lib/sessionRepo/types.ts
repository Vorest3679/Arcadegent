import type {
  ChatImageAttachment,
  ChatSessionDetail,
  ChatSessionSummary,
  ClientSessionStateSnapshot,
  SessionStorageMode,
  ThinkingEffort
} from "../../types";

export type PendingRunRecord = {
  session_id: string;
  run_id: string;
  base_revision: number;
  started_at: string;
  optimistic_user_turn?: {
    content: string;
    images?: ChatImageAttachment[];
    created_at: string;
  };
};

export type StoredSessionSummary = ChatSessionSummary & {
  revision: number;
  deleted_at?: string | null;
};

export type StoredSessionRecord = {
  session_id: string;
  revision: number;
  state: ClientSessionStateSnapshot | null;
  detail: ChatSessionDetail;
  updated_at: string;
};

export type SessionRepoChangeEvent = {
  kind: "sessions_changed" | "session_updated" | "session_deleted";
  sessionId?: string;
};

export type PendingRecoveryResult =
  | { outcome: "committed"; detail: ChatSessionDetail }
  | { outcome: "active"; detail: ChatSessionDetail }
  | { outcome: "interrupted"; detail: ChatSessionDetail | null };

export type OptimisticRunInfo = {
  message: string;
  images?: ChatImageAttachment[];
  createdAt: string;
  reasoningEffort: ThinkingEffort;
  title: string;
  preview: string;
};

export type SubmitPreparation = {
  session_snapshot?: ClientSessionStateSnapshot;
  base_revision?: number;
};

export interface SessionRepository {
  readonly mode: SessionStorageMode;

  listSessions(limit?: number): Promise<ChatSessionSummary[]>;
  getSession(sessionId: string): Promise<ChatSessionDetail | null>;
  deleteSession(sessionId: string): Promise<void>;
  setSessionPinned(sessionId: string, pinned: boolean): Promise<ChatSessionSummary>;
  exportMarkdown(sessionId: string): Promise<{ markdown: string; filename: string }>;

  prepareSubmit(sessionId: string): Promise<SubmitPreparation>;
  recordPendingRun(
    sessionId: string,
    runId: string,
    baseRevision: number,
    optimistic: OptimisticRunInfo
  ): Promise<void>;
  getPendingRun(sessionId: string): Promise<PendingRunRecord | null>;
  clearPendingRun(sessionId: string): Promise<void>;
  commitRunCheckpoint(sessionId: string, runId: string): Promise<ChatSessionDetail | null>;
  recoverPendingRun(sessionId: string, runId: string): Promise<PendingRecoveryResult>;
  markRunInterrupted(
    sessionId: string,
    runId: string,
    reason: string
  ): Promise<ChatSessionDetail | null>;
  cancelRun(sessionId: string, runId: string): Promise<ChatSessionDetail>;

  subscribeChanges(listener: (event: SessionRepoChangeEvent) => void): () => void;
}
