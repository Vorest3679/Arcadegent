import { HttpStatusError } from "../../api/http";
import {
  ackRunCheckpoint,
  cancelChatSession,
  getLegacySession,
  getRunCheckpoint,
  listLegacySessions
} from "../../api/sessionApi";
import type {
  ChatSessionDetail,
  ChatSessionSummary,
  ClientSessionCheckpoint,
  ClientSessionStateSnapshot
} from "../../types";
import {
  STORE_META,
  STORE_PENDING,
  STORE_SESSIONS,
  STORE_SUMMARIES,
  appendDiagnostic,
  idbRequest,
  openSessionDb,
  recordMetaErrorCode,
  requestPersistentStorageOnce,
  txComplete
} from "./idb";
import { extractSessionUsage, renderSessionDetailMarkdown } from "./markdownExport";
import type {
  OptimisticRunInfo,
  PendingRecoveryResult,
  PendingRunRecord,
  SessionRepoChangeEvent,
  SessionRepository,
  StoredSessionRecord,
  StoredSessionSummary,
  SubmitPreparation
} from "./types";

const BROADCAST_CHANNEL_NAME = "arcadegent.sessions.v1";
const LEGACY_IMPORT_META_KEY = "legacy_import_done";
const INTERRUPTED_DEFAULT_REASON = "上次请求已中断或服务端已重启，已保留原有对话上下文，请重新发送。";

function isReplayImageUrl(url: string): boolean {
  return url.startsWith("/api/chat/sessions/") && url.includes("/images/");
}

function collectStateImageDataUrls(state: ClientSessionStateSnapshot | null): Map<string, string> {
  const map = new Map<string, string>();
  if (!state) {
    return map;
  }
  for (const turn of state.turns) {
    if (turn.role !== "user" || !turn.payload || typeof turn.payload !== "object") {
      continue;
    }
    const rawImages = (turn.payload as Record<string, unknown>).images;
    if (!Array.isArray(rawImages)) {
      continue;
    }
    for (const item of rawImages) {
      if (!item || typeof item !== "object") {
        continue;
      }
      const record = item as Record<string, unknown>;
      const id = typeof record.id === "string" ? record.id : "";
      const url = typeof record.url === "string" ? record.url : "";
      if (id && url.toLowerCase().startsWith("data:")) {
        map.set(id, url);
      }
    }
  }
  return map;
}

// Re-hydrates local base64 image attachments from the persisted state snapshot
// so uploaded images continue to render after page reload or backend restart
// without calling server-side /images/{id} replay endpoints.
function hydrateDetailImages(
  detail: ChatSessionDetail,
  state: ClientSessionStateSnapshot | null
): ChatSessionDetail {
  const byId = collectStateImageDataUrls(state);
  if (byId.size === 0) {
    return detail;
  }
  let changed = false;
  const turns = detail.turns.map((turn) => {
    if (!turn.images || turn.images.length === 0) {
      return turn;
    }
    let turnChanged = false;
    const images = turn.images.map((image) => {
      const localUrl = image.id ? byId.get(image.id) : undefined;
      if (localUrl && (!image.url || isReplayImageUrl(image.url) || image.replay_url)) {
        turnChanged = true;
        return { ...image, url: localUrl, replay_url: null };
      }
      return image;
    });
    if (!turnChanged) {
      return turn;
    }
    changed = true;
    return { ...turn, images };
  });
  return changed ? { ...detail, turns } : detail;
}

function toPublicSummary(record: StoredSessionSummary): ChatSessionSummary {
  return {
    session_id: record.session_id,
    title: record.title,
    preview: record.preview ?? null,
    intent: record.intent,
    status: record.status,
    turn_count: record.turn_count,
    artifact_shops: record.artifact_shops ?? [],
    created_at: record.created_at,
    updated_at: record.updated_at,
    pinned_at: record.pinned_at ?? null
  };
}

function withOptimisticUserTurn(
  detail: ChatSessionDetail,
  pending: PendingRunRecord
): ChatSessionDetail {
  const optimistic = pending.optimistic_user_turn;
  if (!optimistic) {
    return detail;
  }
  const last = detail.turns[detail.turns.length - 1];
  if (
    last &&
    last.role === "user" &&
    last.content === optimistic.content &&
    last.created_at === optimistic.created_at
  ) {
    return detail;
  }
  return {
    ...detail,
    turn_count: detail.turns.length + 1,
    turns: [
      ...detail.turns,
      {
        role: "user",
        content: optimistic.content,
        images: optimistic.images,
        created_at: optimistic.created_at
      }
    ]
  };
}

export class IndexedDbSessionRepository implements SessionRepository {
  readonly mode = "client" as const;

  private readonly legacyImportAvailable: boolean;
  private legacyImportPromise: Promise<void> | null = null;
  private legacyImportDone = false;
  private channel: BroadcastChannel | null = null;
  private listeners = new Set<(event: SessionRepoChangeEvent) => void>();

  constructor(options?: { legacyImportAvailable?: boolean }) {
    this.legacyImportAvailable = Boolean(options?.legacyImportAvailable);
    if (typeof BroadcastChannel !== "undefined") {
      try {
        this.channel = new BroadcastChannel(BROADCAST_CHANNEL_NAME);
        this.channel.onmessage = (event: MessageEvent<SessionRepoChangeEvent>) => {
          const payload = event.data;
          if (!payload || typeof payload.kind !== "string") {
            return;
          }
          for (const listener of this.listeners) {
            listener(payload);
          }
        };
      } catch {
        this.channel = null;
      }
    }
  }

  private broadcast(event: SessionRepoChangeEvent): void {
    try {
      this.channel?.postMessage(event);
    } catch {
      // Ignore closed channel errors.
    }
  }

  subscribeChanges(listener: (event: SessionRepoChangeEvent) => void): () => void {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  }

  private async ensureLegacyImported(): Promise<void> {
    if (!this.legacyImportAvailable || this.legacyImportDone) {
      return;
    }
    if (!this.legacyImportPromise) {
      this.legacyImportPromise = this.runLegacyImport().finally(() => {
        this.legacyImportPromise = null;
      });
    }
    await this.legacyImportPromise;
  }

  // One-time read-only migration of legacy Supabase sessions owned by this
  // browser's signed cookie into IndexedDB. Never overwrites existing local
  // sessions and only marks completion after the import succeeds cleanly.
  private async runLegacyImport(): Promise<void> {
    try {
      const db = await openSessionDb();
      const checkTx = db.transaction([STORE_META, STORE_SESSIONS], "readonly");
      const [metaRow, existingKeys] = await Promise.all([
        idbRequest<{ key: string; value: unknown } | undefined>(
          checkTx.objectStore(STORE_META).get(LEGACY_IMPORT_META_KEY)
        ),
        idbRequest<IDBValidKey[]>(checkTx.objectStore(STORE_SESSIONS).getAllKeys())
      ]);
      if (metaRow?.value === "1") {
        this.legacyImportDone = true;
        return;
      }

      const existingIds = new Set(existingKeys.map((key) => String(key)));
      const legacySummaries = await listLegacySessions(60);
      let importedCount = 0;
      let hadTransientFailure = false;

      for (const legacySummary of legacySummaries) {
        if (existingIds.has(legacySummary.session_id)) {
          continue;
        }
        try {
          const snapshot = await getLegacySession(legacySummary.session_id);
          requestPersistentStorageOnce();
          const writeTx = db.transaction([STORE_SUMMARIES, STORE_SESSIONS], "readwrite");
          const summariesStore = writeTx.objectStore(STORE_SUMMARIES);
          const sessionsStore = writeTx.objectStore(STORE_SESSIONS);
          const alreadyLocal = await idbRequest<StoredSessionRecord | undefined>(
            sessionsStore.get(snapshot.session_id)
          );
          if (!alreadyLocal) {
            summariesStore.put({
              ...snapshot.summary,
              pinned_at: legacySummary.pinned_at ?? snapshot.summary.pinned_at ?? null,
              revision: snapshot.revision
            } satisfies StoredSessionSummary);
            sessionsStore.put({
              session_id: snapshot.session_id,
              revision: snapshot.revision,
              state: snapshot.state,
              detail: snapshot.detail,
              updated_at: snapshot.detail.updated_at
            } satisfies StoredSessionRecord);
            importedCount += 1;
          }
          await txComplete(writeTx);
        } catch (err) {
          if (err instanceof HttpStatusError && err.status === 404) {
            continue;
          }
          hadTransientFailure = true;
        }
      }

      if (!hadTransientFailure) {
        const doneTx = db.transaction([STORE_META], "readwrite");
        doneTx.objectStore(STORE_META).put({ key: LEGACY_IMPORT_META_KEY, value: "1" });
        await txComplete(doneTx);
        this.legacyImportDone = true;
      }

      if (importedCount > 0) {
        void appendDiagnostic({ event: "legacy_sessions_imported", code: String(importedCount) });
        this.broadcast({ kind: "sessions_changed" });
      }
    } catch {
      // Best-effort migration: never block local usage if legacy storage is unreachable.
    }
  }

  async listSessions(limit = 60): Promise<ChatSessionSummary[]> {
    await this.ensureLegacyImported();
    const db = await openSessionDb();
    const tx = db.transaction([STORE_SUMMARIES], "readonly");
    const rows = await idbRequest<StoredSessionSummary[]>(
      tx.objectStore(STORE_SUMMARIES).getAll()
    );
    const active = rows
      .filter((row) => !row.deleted_at)
      .sort((a, b) => b.updated_at.localeCompare(a.updated_at))
      .slice(0, Math.max(1, limit));
    return active.map(toPublicSummary);
  }

  async getSession(sessionId: string): Promise<ChatSessionDetail | null> {
    const db = await openSessionDb();
    const readLocal = async () => {
      const tx = db.transaction([STORE_SESSIONS, STORE_PENDING], "readonly");
      return Promise.all([
        idbRequest<StoredSessionRecord | undefined>(tx.objectStore(STORE_SESSIONS).get(sessionId)),
        idbRequest<PendingRunRecord | undefined>(tx.objectStore(STORE_PENDING).get(sessionId))
      ]);
    };
    let [record, pending] = await readLocal();
    if (!record && this.legacyImportAvailable && !this.legacyImportDone) {
      await this.ensureLegacyImported();
      [record, pending] = await readLocal();
    }
    if (!record) {
      return null;
    }
    let detail = hydrateDetailImages(record.detail, record.state);
    if (pending) {
      detail = {
        ...withOptimisticUserTurn(detail, pending),
        status: "running",
        current_run: { run_id: pending.run_id, status: "running" }
      };
    }
    return detail;
  }

  async prepareSubmit(sessionId: string): Promise<SubmitPreparation> {
    const db = await openSessionDb();
    const tx = db.transaction([STORE_SESSIONS], "readonly");
    const record = await idbRequest<StoredSessionRecord | undefined>(
      tx.objectStore(STORE_SESSIONS).get(sessionId)
    );
    if (!record || !record.state) {
      return { base_revision: 0 };
    }
    return {
      session_snapshot: record.state,
      base_revision: record.revision
    };
  }

  async recordPendingRun(
    sessionId: string,
    runId: string,
    baseRevision: number,
    optimistic: OptimisticRunInfo
  ): Promise<void> {
    requestPersistentStorageOnce();
    const db = await openSessionDb();
    const tx = db.transaction([STORE_SUMMARIES, STORE_SESSIONS, STORE_PENDING], "readwrite");
    const summariesStore = tx.objectStore(STORE_SUMMARIES);
    const sessionsStore = tx.objectStore(STORE_SESSIONS);
    const pendingStore = tx.objectStore(STORE_PENDING);

    const [existingSummary, existingSession] = await Promise.all([
      idbRequest<StoredSessionSummary | undefined>(summariesStore.get(sessionId)),
      idbRequest<StoredSessionRecord | undefined>(sessionsStore.get(sessionId))
    ]);

    const pendingRecord: PendingRunRecord = {
      session_id: sessionId,
      run_id: runId,
      base_revision: baseRevision,
      started_at: optimistic.createdAt,
      optimistic_user_turn: {
        content: optimistic.message,
        images: optimistic.images,
        created_at: optimistic.createdAt
      }
    };
    pendingStore.put(pendingRecord);

    const nextSummary: StoredSessionSummary = {
      session_id: sessionId,
      title: existingSummary?.title || optimistic.title,
      preview: optimistic.preview,
      intent: existingSummary?.intent ?? "search",
      status: "running",
      turn_count: (existingSummary?.turn_count ?? 0) + 1,
      artifact_shops: existingSummary?.artifact_shops ?? [],
      created_at: existingSummary?.created_at ?? optimistic.createdAt,
      updated_at: optimistic.createdAt,
      pinned_at: existingSummary?.pinned_at ?? null,
      revision: existingSummary?.revision ?? baseRevision
    };
    summariesStore.put(nextSummary);

    if (!existingSession) {
      const placeholderDetail: ChatSessionDetail = {
        session_id: sessionId,
        intent: "search",
        active_subagent: "main_agent",
        status: "running",
        current_run: { run_id: runId, status: "running" },
        last_error: null,
        reply: null,
        shops: [],
        route: null,
        client_location: null,
        destination: null,
        view_payload: null,
        reasoning_effort: optimistic.reasoningEffort,
        turn_count: 1,
        created_at: optimistic.createdAt,
        updated_at: optimistic.createdAt,
        turns: [
          {
            role: "user",
            content: optimistic.message,
            images: optimistic.images,
            created_at: optimistic.createdAt
          }
        ]
      };
      sessionsStore.put({
        session_id: sessionId,
        revision: 0,
        state: null,
        detail: placeholderDetail,
        updated_at: optimistic.createdAt
      } satisfies StoredSessionRecord);
    }

    await txComplete(tx);
    void appendDiagnostic({ event: "pending_recorded", session_ref: sessionId });
    this.broadcast({ kind: "sessions_changed", sessionId });
  }

  async getPendingRun(sessionId: string): Promise<PendingRunRecord | null> {
    const db = await openSessionDb();
    const tx = db.transaction([STORE_PENDING], "readonly");
    const pending = await idbRequest<PendingRunRecord | undefined>(
      tx.objectStore(STORE_PENDING).get(sessionId)
    );
    return pending ?? null;
  }

  async clearPendingRun(sessionId: string): Promise<void> {
    const db = await openSessionDb();
    const tx = db.transaction([STORE_PENDING], "readwrite");
    tx.objectStore(STORE_PENDING).delete(sessionId);
    await txComplete(tx);
  }

  private async persistCheckpoint(checkpoint: ClientSessionCheckpoint): Promise<ChatSessionDetail> {
    requestPersistentStorageOnce();
    const db = await openSessionDb();
    const tx = db.transaction([STORE_SUMMARIES, STORE_SESSIONS, STORE_PENDING], "readwrite");
    const summariesStore = tx.objectStore(STORE_SUMMARIES);
    const sessionsStore = tx.objectStore(STORE_SESSIONS);
    const pendingStore = tx.objectStore(STORE_PENDING);

    const [existingSummary, existingSession, existingPending] = await Promise.all([
      idbRequest<StoredSessionSummary | undefined>(summariesStore.get(checkpoint.session_id)),
      idbRequest<StoredSessionRecord | undefined>(sessionsStore.get(checkpoint.session_id)),
      idbRequest<PendingRunRecord | undefined>(pendingStore.get(checkpoint.session_id))
    ]);

    const existingRunId = existingSession?.detail.current_run?.run_id ?? null;
    const isStaleRevision =
      existingSession !== undefined &&
      (checkpoint.revision < existingSession.revision ||
        (checkpoint.revision === existingSession.revision &&
          existingRunId !== null &&
          existingRunId !== checkpoint.run_id));

    if (isStaleRevision && existingSession) {
      if (existingPending && existingPending.run_id === checkpoint.run_id) {
        pendingStore.delete(checkpoint.session_id);
      }
      await txComplete(tx);
      void appendDiagnostic({
        event: "checkpoint_stale_skipped",
        session_ref: checkpoint.session_id
      });
      void ackRunCheckpoint(checkpoint.session_id, checkpoint.run_id).catch(() => undefined);
      return hydrateDetailImages(existingSession.detail, existingSession.state);
    }

    const nextSummary: StoredSessionSummary = {
      ...checkpoint.summary,
      pinned_at: existingSummary?.pinned_at ?? null,
      revision: checkpoint.revision
    };
    const nextRecord: StoredSessionRecord = {
      session_id: checkpoint.session_id,
      revision: checkpoint.revision,
      state: checkpoint.state,
      detail: checkpoint.detail,
      updated_at: checkpoint.detail.updated_at
    };

    summariesStore.put(nextSummary);
    sessionsStore.put(nextRecord);
    if (!existingPending || existingPending.run_id === checkpoint.run_id) {
      pendingStore.delete(checkpoint.session_id);
    }
    await txComplete(tx);

    void recordMetaErrorCode(null);
    void appendDiagnostic({ event: "checkpoint_committed", session_ref: checkpoint.session_id });
    void ackRunCheckpoint(checkpoint.session_id, checkpoint.run_id).catch(() => undefined);
    this.broadcast({ kind: "session_updated", sessionId: checkpoint.session_id });
    return hydrateDetailImages(checkpoint.detail, checkpoint.state);
  }

  async commitRunCheckpoint(sessionId: string, runId: string): Promise<ChatSessionDetail | null> {
    try {
      const checkpoint = await getRunCheckpoint(sessionId, runId);
      return await this.persistCheckpoint(checkpoint);
    } catch (error) {
      if (error instanceof HttpStatusError && error.status === 404) {
        return null;
      }
      throw error;
    }
  }

  async recoverPendingRun(sessionId: string, runId: string): Promise<PendingRecoveryResult> {
    try {
      const checkpoint = await getRunCheckpoint(sessionId, runId);
      const detail = await this.persistCheckpoint(checkpoint);
      return { outcome: "committed", detail };
    } catch (error) {
      if (error instanceof HttpStatusError && error.status === 409) {
        const current = await this.getSession(sessionId);
        if (current) {
          return {
            outcome: "active",
            detail: {
              ...current,
              status: "running",
              current_run: { run_id: runId, status: "running" }
            }
          };
        }
      }
      if (error instanceof HttpStatusError && error.status === 404) {
        const interrupted = await this.markRunInterrupted(
          sessionId,
          runId,
          INTERRUPTED_DEFAULT_REASON
        );
        return { outcome: "interrupted", detail: interrupted };
      }
      const fallback = await this.getSession(sessionId);
      if (fallback) {
        return { outcome: "active", detail: fallback };
      }
      return { outcome: "interrupted", detail: null };
    }
  }

  async markRunInterrupted(
    sessionId: string,
    runId: string,
    reason: string
  ): Promise<ChatSessionDetail | null> {
    const db = await openSessionDb();
    const tx = db.transaction([STORE_SUMMARIES, STORE_SESSIONS, STORE_PENDING], "readwrite");
    const summariesStore = tx.objectStore(STORE_SUMMARIES);
    const sessionsStore = tx.objectStore(STORE_SESSIONS);
    const pendingStore = tx.objectStore(STORE_PENDING);

    const [existingSummary, existingSession, existingPending] = await Promise.all([
      idbRequest<StoredSessionSummary | undefined>(summariesStore.get(sessionId)),
      idbRequest<StoredSessionRecord | undefined>(sessionsStore.get(sessionId)),
      idbRequest<PendingRunRecord | undefined>(pendingStore.get(sessionId))
    ]);

    // Never clobber a newer pending run or already-committed newer run from another tab.
    if (existingPending && existingPending.run_id !== runId) {
      await txComplete(tx);
      return existingSession
        ? hydrateDetailImages(existingSession.detail, existingSession.state)
        : null;
    }
    const committedRunId = existingSession?.detail.current_run?.run_id ?? null;
    if (!existingPending && existingSession && committedRunId && committedRunId !== runId) {
      await txComplete(tx);
      return hydrateDetailImages(existingSession.detail, existingSession.state);
    }

    if (existingPending && existingPending.run_id === runId) {
      pendingStore.delete(sessionId);
    }

    if (!existingSession) {
      await txComplete(tx);
      return null;
    }

    const updatedDetail: ChatSessionDetail = {
      ...existingSession.detail,
      status: "failed",
      current_run: { run_id: runId, status: "failed" },
      last_error: reason
    };
    sessionsStore.put({
      ...existingSession,
      detail: updatedDetail
    });
    if (existingSummary) {
      summariesStore.put({
        ...existingSummary,
        status: "failed"
      });
    }
    await txComplete(tx);

    void recordMetaErrorCode("run_interrupted");
    void appendDiagnostic({
      event: "run_interrupted",
      session_ref: sessionId,
      code: "checkpoint_unavailable"
    });
    this.broadcast({ kind: "session_updated", sessionId });
    return hydrateDetailImages(updatedDetail, existingSession.state);
  }

  async cancelRun(sessionId: string, runId: string): Promise<ChatSessionDetail> {
    try {
      const cancelledDetail = await cancelChatSession(sessionId, runId);
      const committed = await this.commitRunCheckpoint(sessionId, runId);
      if (committed) {
        return committed;
      }
      await this.clearPendingRun(sessionId);
      return cancelledDetail;
    } catch (error) {
      if (error instanceof HttpStatusError && error.status === 404) {
        const committed = await this.commitRunCheckpoint(sessionId, runId);
        if (committed) {
          return committed;
        }
        const interrupted = await this.markRunInterrupted(
          sessionId,
          runId,
          INTERRUPTED_DEFAULT_REASON
        );
        if (interrupted) {
          return interrupted;
        }
      }
      throw error;
    }
  }

  async setSessionPinned(sessionId: string, pinned: boolean): Promise<ChatSessionSummary> {
    requestPersistentStorageOnce();
    const db = await openSessionDb();
    const tx = db.transaction([STORE_SUMMARIES], "readwrite");
    const store = tx.objectStore(STORE_SUMMARIES);
    const existing = await idbRequest<StoredSessionSummary | undefined>(store.get(sessionId));
    if (!existing) {
      throw new Error("会话不存在或已被删除。");
    }
    const updated: StoredSessionSummary = {
      ...existing,
      pinned_at: pinned ? new Date().toISOString() : null
    };
    store.put(updated);
    await txComplete(tx);
    this.broadcast({ kind: "sessions_changed", sessionId });
    return toPublicSummary(updated);
  }

  async deleteSession(sessionId: string): Promise<void> {
    const db = await openSessionDb();
    const tx = db.transaction([STORE_SUMMARIES, STORE_SESSIONS, STORE_PENDING], "readwrite");
    tx.objectStore(STORE_SUMMARIES).delete(sessionId);
    tx.objectStore(STORE_SESSIONS).delete(sessionId);
    tx.objectStore(STORE_PENDING).delete(sessionId);
    await txComplete(tx);
    void appendDiagnostic({ event: "session_deleted", session_ref: sessionId });
    this.broadcast({ kind: "session_deleted", sessionId });
  }

  async exportMarkdown(sessionId: string): Promise<{ markdown: string; filename: string }> {
    const db = await openSessionDb();
    const tx = db.transaction([STORE_SUMMARIES, STORE_SESSIONS], "readonly");
    const [summary, record] = await Promise.all([
      idbRequest<StoredSessionSummary | undefined>(tx.objectStore(STORE_SUMMARIES).get(sessionId)),
      idbRequest<StoredSessionRecord | undefined>(tx.objectStore(STORE_SESSIONS).get(sessionId))
    ]);
    if (!record) {
      throw new Error("会话不存在或尚未保存。");
    }
    const title = summary?.title || "New chat";
    return {
      markdown: renderSessionDetailMarkdown(record.detail, title, {
        usage: extractSessionUsage(record.state)
      }),
      filename: `arcadegent-session-${sessionId}.md`
    };
  }
}
