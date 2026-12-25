import { FormEvent, useEffect, useRef, useState } from "react";
import { HttpStatusError } from "../api/http";
import { dispatchChatSession } from "../api/sessionApi";
import {
  loadCachedClientLocation,
  resolveClientLocationForSessionStart,
  warmupClientLocationCache
} from "../lib/map/clientLocation";
import {
  readStoredActiveSessionId,
  writeStoredActiveSessionId
} from "../lib/session/storage";
import {
  appendError,
  appendUser,
  feedFromDetail,
  mergeOpenRound,
  preserveLiveImages,
  withoutOpenRound
} from "../lib/session/feed";
import { imageSummaryLabel, toWireImages } from "../lib/chat/imageAttachments";
import { toUserErrorText } from "../lib/errorText";
import { isRunActive, makeSessionId } from "../lib/session/detail";
import {
  resetSessionRepository,
  resolveSessionRepository,
  triggerMarkdownDownload,
  type SessionRepository
} from "../lib/sessionRepo";
import { useAppStore } from "../stores/appStore";
import { useChatFeedStore } from "../stores/chatFeedStore";
import { useRunStore } from "../stores/runStore";
import { useSessionStore } from "../stores/sessionStore";
import type { AppRoute, ChatSessionDetail } from "../types";
import { RUN_STREAM_MAX_RETRIES } from "../lib/session/sse/runStream";
import { useRunStream } from "./useRunStream";

// Current snapshots; callbacks and async code must read fresh state, not a captured render.
const appState = () => useAppStore.getState();
const sessionState = () => useSessionStore.getState();
const runState = () => useRunStore.getState();
const feedState = () => useChatFeedStore.getState();

function readChatSessionId(route: AppRoute): string | null {
  return route.view === "chat" ? route.sessionId ?? null : null;
}

// While the chat view is open, the URL names its session. Other views own the
// URL, so background session reloads must not rewrite them.
function syncChatUrl(sessionId: string | null, options: { replace?: boolean } = {}): void {
  const app = appState();
  if (app.route.view !== "chat" || readChatSessionId(app.route) === sessionId) {
    return;
  }
  app.navigate({ view: "chat", sessionId }, { replace: options.replace });
}

// Errors are part of the chat feed, after whatever the user was looking at.
function pushError(message: string): void {
  feedState().setFeed((feed) => appendError(feed, message, new Date().toISOString()));
}

function isClientStorageMismatchError(error: unknown): boolean {
  return error instanceof HttpStatusError && error.code === "session_storage_client";
}

// Orchestrates the chat view: session list and detail, send, delete, switch,
// export and refresh-recovery via the resolved SessionRepository.
export function useChatSessionController() {
  const [clientLocation, setClientLocation] = useState(loadCachedClientLocation);

  const repoRef = useRef<SessionRepository | null>(null);
  const sessionGenerationRef = useRef(0);
  // Only the latest detail request may apply; an older response (e.g. the
  // running snapshot requested on stream.reset) must not overwrite a newer one.
  const detailRequestRef = useRef(0);
  // One pin / export request per session at a time: a double click must not race itself.
  const pinRequestsRef = useRef(new Set<string>());
  const exportRequestsRef = useRef(new Set<string>());
  // Last loaded detail per session: shown at once on switching while the fresh one loads.
  const detailCacheRef = useRef(new Map<string, ChatSessionDetail>());
  // StrictMode runs mount effects twice; bootstrapping twice would race the
  // URL session against the list's fallback selection.
  const bootstrappedRef = useRef(false);

  async function getRepo(): Promise<SessionRepository> {
    if (!repoRef.current) {
      const repo = await resolveSessionRepository();
      repoRef.current = repo;
      sessionState().setStorageMode(repo.mode);
    }
    return repoRef.current;
  }

  function handleClientStorageMismatch(): void {
    repoRef.current = null;
    resetSessionRepository();
  }

  const { startStream, commitRunLocally, resetRunView } =
    useRunStream({
      // The run's reply becomes a history turn once the checkpoint/detail is
      // loaded; the composer stays locked until then (applySessionDetail releases it).
      onTerminal: (sessionId, runId) => {
        void finishRunHandOver(sessionId, runId);
      },
      onReset: (sessionId) => {
        void loadSession(sessionId, { preserveStreamState: true, reconnectStream: false });
      },
      onGiveUp: (sessionId, runId) => void giveUpRun(sessionId, runId)
    });

  useEffect(() => {
    let unsubscribe: (() => void) | null = null;
    let disposed = false;

    void getRepo().then((repo) => {
      if (disposed) {
        return;
      }
      unsubscribe = repo.subscribeChanges((event) => {
        const activeId = sessionState().activeSessionId;
        if (event.kind === "session_deleted" && event.sessionId) {
          detailCacheRef.current.delete(event.sessionId);
          if (event.sessionId === activeId) {
            startNewSession({ replace: true });
          }
          void loadSessionList(undefined, { preserveStreamState: true, keepActive: true });
          return;
        }
        void loadSessionList(activeId ?? undefined, { preserveStreamState: true, keepActive: true });
        if (
          event.kind === "session_updated" &&
          event.sessionId &&
          event.sessionId === activeId &&
          !runState().awaitingAssistant
        ) {
          void loadSession(event.sessionId, { preserveStreamState: true, reconnectStream: false });
        }
      });
    });

    if (!bootstrappedRef.current) {
      bootstrappedRef.current = true;
      const initialSessionId = readChatSessionId(appState().route);
      if (initialSessionId) {
        void openInitialSession(initialSessionId);
      } else {
        void loadSessionList(readStoredActiveSessionId() || undefined);
      }
      void warmupClientLocationCache().then(setClientLocation);
    }

    return () => {
      disposed = true;
      unsubscribe?.();
    };
  }, []);

  async function finishRunHandOver(sessionId: string, runId: string): Promise<void> {
    const isLatest = beginDetailRequest();
    try {
      const repo = await getRepo();
      const detail = await repo.commitRunCheckpoint(sessionId, runId);
      if (!isLatest()) {
        void loadSessionList(undefined, { preserveStreamState: true, keepActive: true });
        return;
      }
      if (!detail) {
        if (repo.mode === "client") {
          const interrupted = await repo.markRunInterrupted(
            sessionId,
            runId,
            "本次请求的检查点已过期，已保留原有对话上下文，请重新发送。"
          );
          if (interrupted) {
            detailCacheRef.current.set(sessionId, interrupted);
            applySessionDetail(sessionId, interrupted, {
              preserveStreamState: true,
              reconnectStream: false
            });
            if (!interrupted.last_error) {
              pushError("本次请求的检查点已过期，请重新发送。");
            }
            void loadSessionList(sessionId, { preserveStreamState: true });
            return;
          }
        }
        commitRunLocally(runId);
        void loadSessionList(sessionId, { preserveStreamState: true });
        return;
      }
      detailCacheRef.current.set(sessionId, detail);
      applySessionDetail(sessionId, detail, {
        preserveStreamState: true,
        reconnectStream: true
      });
      void loadSessionList(sessionId, { preserveStreamState: true });
    } catch (err) {
      if (!isLatest()) {
        return;
      }
      if (isClientStorageMismatchError(err)) {
        handleClientStorageMismatch();
        commitRunLocally(runId);
        return;
      }
      pushError(toUserErrorText(err, "加载会话失败，请稍后重试。"));
      commitRunLocally(runId);
      void loadSessionList(sessionId, { preserveStreamState: true });
    }
  }

  // A direct link to /session names the session to open, even when it is older
  // than the sidebar's recent list.
  async function openInitialSession(sessionId: string): Promise<void> {
    const generation = sessionGenerationRef.current;
    const detail = await loadSession(sessionId);
    // The user already picked another session while the link was loading.
    if (generation !== sessionGenerationRef.current) {
      return;
    }
    if (detail) {
      void loadSessionList(sessionId, { keepActive: true });
      return;
    }
    void loadSessionList();
  }

  async function giveUpRun(sessionId: string, runId: string): Promise<void> {
    pushError(`实时连接中断，已尝试重连 ${RUN_STREAM_MAX_RETRIES} 次；正在停止本次请求。`);
    const isLatest = beginDetailRequest();
    try {
      const repo = await getRepo();
      if (repo.mode === "client") {
        const committed = await repo.commitRunCheckpoint(sessionId, runId);
        const detail = committed ?? (await repo.cancelRun(sessionId, runId));
        if (isLatest()) {
          detailCacheRef.current.set(sessionId, detail);
          applySessionDetail(sessionId, detail, {
            preserveStreamState: true,
            reconnectStream: isRunActive(detail)
          });
          void loadSessionList(sessionId, { preserveStreamState: true });
        }
        return;
      }
      // Remote mode: only cancel when the run we lost is still the one running.
      let detail = await repo.getSession(sessionId);
      if (detail && detail.current_run?.run_id === runId && isRunActive(detail)) {
        detail = await repo.cancelRun(sessionId, runId);
      }
      if (isLatest() && detail) {
        // If another tab started a newer run meanwhile, follow it; otherwise
        // keep the merged view and release the composer.
        detailCacheRef.current.set(sessionId, detail);
        applySessionDetail(sessionId, detail, {
          preserveStreamState: true,
          reconnectStream: isRunActive(detail)
        });
      }
    } catch (err) {
      if (!isLatest()) {
        return;
      }
      pushError(toUserErrorText(err, "停止中断会话失败，请稍后重试。"));
      void loadSession(sessionId, {
        preserveStreamState: true,
        reconnectStream: false,
        onFailure: () => commitRunLocally(runId)
      });
    }
  }

  function beginDetailRequest(): () => boolean {
    const generation = sessionGenerationRef.current;
    const request = ++detailRequestRef.current;
    return () => generation === sessionGenerationRef.current && request === detailRequestRef.current;
  }

  function applySessionDetail(
    sessionId: string,
    detail: ChatSessionDetail,
    options?: { preserveStreamState?: boolean; reconnectStream?: boolean }
  ): void {
    const preserveStreamState = options?.preserveStreamState ?? false;
    const reconnectStream = options?.reconnectStream ?? true;
    const store = sessionState();
    const sameSession = store.activeSessionId === sessionId;
    const liveFeed = sameSession ? feedState() : null;

    store.setActiveSessionId(sessionId);
    writeStoredActiveSessionId(sessionId);
    syncChatUrl(sessionId, { replace: true });
    const run = detail.current_run ?? null;
    const runActive = isRunActive(detail);

    if (!preserveStreamState && !runActive) {
      resetRunView();
    }
    runState().setActiveSubagent(detail.active_subagent || null);
    store.setActiveSessionStatus(detail.status);
    store.setReasoningEffort(detail.reasoning_effort ?? "medium");

    const rawFeed = feedFromDetail(detail);
    const feed = liveFeed ? preserveLiveImages(rawFeed, liveFeed) : rawFeed;
    if (run && runActive) {
      runState().setAwaitingAssistant(true);
      if (reconnectStream) {
        // Without a cursor the run log replays the whole run, text included,
        // so the open round is rebuilt from the replay.
        feedState().setFeed(withoutOpenRound(feed));
        startStream(sessionId, run.run_id);
      } else {
        // stream.reset: the stream goes on from its cursor; keep what it
        // already showed of the output in progress.
        feedState().setFeed((live) => mergeOpenRound(feed, live));
      }
      return;
    }

    // The history replaces the live items in the same render; keys match, so
    // nothing on screen is remounted.
    feedState().setFeed(feed);
    runState().setActiveRunId(run?.run_id ?? null);
    runState().setAwaitingAssistant(false);
  }

  async function loadSessionList(
    preferredSessionId?: string,
    options?: { preserveStreamState?: boolean; keepActive?: boolean }
  ): Promise<void> {
    const preserveStreamState = options?.preserveStreamState ?? false;
    const generation = sessionGenerationRef.current;
    const store = sessionState();
    const showLoading = !preserveStreamState;
    if (showLoading) {
      store.setSessionsLoading(true);
    }

    try {
      const repo = await getRepo();
      const rows = await repo.listSessions(60);
      // The user switched sessions (or started a new one) while the list was
      // loading: its fallback selection must not pull the view back.
      if (generation !== sessionGenerationRef.current) {
        return;
      }
      const latestStore = sessionState();
      const activeOptimisticSession = preserveStreamState && latestStore.activeSessionStatus === "running"
        ? latestStore.sessions.find((item) => item.session_id === latestStore.activeSessionId)
        : null;
      const nextRows = activeOptimisticSession && !rows.some((item) => item.session_id === activeOptimisticSession.session_id)
        ? [activeOptimisticSession, ...rows]
        : rows;
      latestStore.setSessions(nextRows);

      if (!nextRows.length) {
        // A URL-selected session may exist even when the recent list is empty
        // (or inconsistent); keep what the explicit link already loaded.
        if (options?.keepActive && latestStore.activeSessionId) {
          return;
        }
        writeStoredActiveSessionId(null);
        latestStore.setActiveSessionId(null);
        latestStore.setActiveSessionStatus(null);
        syncChatUrl(null, { replace: true });
        feedState().resetFeed();
        // A background reload leaves the stream to whoever started it.
        if (preserveStreamState) {
          runState().resetRunState();
        } else {
          resetRunView();
        }
        return;
      }

      const currentActiveSessionId = latestStore.activeSessionId;
      const currentActiveStatus = latestStore.activeSessionStatus;
      const hasPreferred = preferredSessionId ? nextRows.some((item) => item.session_id === preferredSessionId) : false;
      const hasActive = currentActiveSessionId
        ? nextRows.some((item) => item.session_id === currentActiveSessionId)
        : false;
      const targetId = hasPreferred
        ? preferredSessionId
        : hasActive
          ? currentActiveSessionId
          : options?.keepActive && currentActiveSessionId
            ? null
            : currentActiveSessionId && currentActiveStatus === "running"
              ? null
              : nextRows[0].session_id;

      if (targetId && targetId !== currentActiveSessionId) {
        await loadSession(targetId, { preserveStreamState, reconnectStream: true });
      }
    } catch (err) {
      if (isClientStorageMismatchError(err)) {
        handleClientStorageMismatch();
        return;
      }
      if (generation === sessionGenerationRef.current) {
        pushError(toUserErrorText(err, "加载会话列表失败，请稍后重试。"));
      }
    } finally {
      if (showLoading) {
        sessionState().setSessionsLoading(false);
      }
    }
  }

  async function loadSession(
    sessionId: string,
    options?: { preserveStreamState?: boolean; reconnectStream?: boolean; onFailure?: () => void }
  ): Promise<ChatSessionDetail | null> {
    const preserveStreamState = options?.preserveStreamState ?? false;
    const reconnectStream = options?.reconnectStream ?? true;
    const isLatest = beginDetailRequest();
    const store = sessionState();
    // A background reload (hand-over, reset) keeps the content on screen; only
    // an explicit load shows the loading banner.
    if (!preserveStreamState) {
      store.setActiveSessionId(sessionId);
      store.setTurnsLoading(true);
    }

    try {
      const repo = await getRepo();
      if (repo.mode === "client" && reconnectStream) {
        const pending = await repo.getPendingRun(sessionId);
        if (pending) {
          const recovered = await repo.recoverPendingRun(sessionId, pending.run_id);
          if (!isLatest()) {
            return null;
          }
          if (recovered.outcome === "committed") {
            detailCacheRef.current.set(sessionId, recovered.detail);
            applySessionDetail(sessionId, recovered.detail, {
              preserveStreamState,
              reconnectStream: false
            });
            void loadSessionList(sessionId, { preserveStreamState: true });
            return recovered.detail;
          }
          if (recovered.outcome === "active") {
            detailCacheRef.current.set(sessionId, recovered.detail);
            applySessionDetail(sessionId, recovered.detail, {
              preserveStreamState,
              reconnectStream: true
            });
            return recovered.detail;
          }
          if (recovered.detail) {
            detailCacheRef.current.set(sessionId, recovered.detail);
            applySessionDetail(sessionId, recovered.detail, {
              preserveStreamState,
              reconnectStream: false
            });
            if (!recovered.detail.last_error) {
              pushError("上次请求已中断或服务端已重启，已保留原有对话上下文，请重新发送。");
            }
            void loadSessionList(sessionId, { preserveStreamState: true });
            return recovered.detail;
          }
        }
      }

      const detail = await repo.getSession(sessionId);
      if (!isLatest()) {
        return null;
      }
      if (!detail) {
        pushError("会话不存在或已删除。");
        options?.onFailure?.();
        return null;
      }
      detailCacheRef.current.set(sessionId, detail);
      applySessionDetail(sessionId, detail, { preserveStreamState, reconnectStream });
      return detail;
    } catch (err) {
      if (!isLatest()) {
        return null;
      }
      if (isClientStorageMismatchError(err)) {
        handleClientStorageMismatch();
        options?.onFailure?.();
        return null;
      }
      pushError(toUserErrorText(err, "加载会话失败，请稍后重试。"));
      options?.onFailure?.();
      return null;
    } finally {
      if (isLatest()) {
        sessionState().setTurnsLoading(false);
      }
    }
  }

  function openChatView(): void {
    const app = appState();
    app.navigate({ view: "chat", sessionId: sessionState().activeSessionId });
    app.setSidebarOpen(false);
  }

  function openArcadesView(): void {
    const app = appState();
    app.setViewMode("arcades");
    app.setSidebarOpen(false);
  }

  function startNewSession(options: { replace?: boolean; syncUrl?: boolean } = {}): void {
    sessionGenerationRef.current += 1;
    resetRunView();
    const app = appState();
    app.navigate(
      { view: "chat", sessionId: null },
      { replace: options.replace, syncUrl: options.syncUrl }
    );
    app.setInputValue("");
    app.clearPendingImages();
    app.setSidebarOpen(false);
    const store = sessionState();
    store.resetActiveSessionState();
    feedState().resetFeed();
    store.setTurnsLoading(false);
    writeStoredActiveSessionId(null);
  }

  async function submitChat(event: FormEvent): Promise<void> {
    event.preventDefault();
    const currentState = sessionState();
    const rawInput = appState().inputValue;
    const rawImages = appState().pendingImages;
    const rawImagesGeneration = appState().pendingImagesGeneration;
    const message = rawInput.trim();
    if ((!message && rawImages.length === 0) || currentState.sending || runState().awaitingAssistant) {
      return;
    }

    const wireImages = toWireImages(rawImages);
    const summaryText = message || imageSummaryLabel(wireImages.length);
    const optimisticTitle = summaryText.replace(/\s+/g, " ").slice(0, 32);
    const optimisticPreview = summaryText.replace(/\s+/g, " ").slice(0, 72);
    const isNewSession = !currentState.activeSessionId;
    const previousSessionId = currentState.activeSessionId;
    const previousSessionStatus = currentState.activeSessionStatus;
    const previousSessions = currentState.sessions;
    const previousRunId = runState().activeRunId;
    const previousFeed = { items: feedState().items, toolStatus: feedState().toolStatus };
    const sessionId = currentState.activeSessionId || makeSessionId();
    const optimisticCreatedAt = new Date().toISOString();

    const sendGeneration = ++sessionGenerationRef.current;
    // No run id until dispatch answers; awaitingAssistant shows the run indicator.
    resetRunView();
    feedState().setFeed((feed) => appendUser(feed, message, optimisticCreatedAt, wireImages));
    runState().setAwaitingAssistant(true);
    currentState.setTurnsLoading(false);
    currentState.setSending(true);
    currentState.setSessions((previous) => {
      const existing = previous.find((item) => item.session_id === sessionId);
      const optimistic = {
        session_id: sessionId,
        title: existing?.title ?? optimisticTitle,
        preview: optimisticPreview,
        intent: existing?.intent ?? ("search" as const),
        status: "running" as const,
        turn_count: (existing?.turn_count ?? 0) + 1,
        created_at: existing?.created_at ?? optimisticCreatedAt,
        updated_at: optimisticCreatedAt,
        pinned_at: existing?.pinned_at ?? null
      };
      return [optimistic, ...previous.filter((item) => item.session_id !== sessionId)];
    });

    try {
      const repo = await getRepo();
      const [location, prep] = await Promise.all([
        isNewSession ? resolveClientLocationForSessionStart() : Promise.resolve(undefined),
        repo.prepareSubmit(sessionId)
      ]);
      if (isNewSession) {
        setClientLocation(location ?? null);
      }
      // The user may have switched sessions while the location was resolving.
      // The message is still sent; an unchanged tab owns the resulting view.
      if (sendGeneration === sessionGenerationRef.current && appState().inputValue === rawInput) {
        appState().setInputValue("");
      }
      if (
        sendGeneration === sessionGenerationRef.current &&
        appState().pendingImagesGeneration === rawImagesGeneration
      ) {
        appState().clearPendingImages();
      }
      if (sendGeneration === sessionGenerationRef.current) {
        const store = sessionState();
        store.setActiveSessionId(sessionId);
        writeStoredActiveSessionId(sessionId);
        syncChatUrl(sessionId, { replace: true });
        store.setActiveSessionStatus("running");
      }

      const dispatched = await dispatchChatSession({
        session_id: sessionId,
        message,
        images: wireImages.length > 0 ? wireImages : undefined,
        location: location ?? undefined,
        page_size: 5,
        reasoning_effort: currentState.reasoningEffort,
        disabled_tools: currentState.webFetchEnabled ? undefined : ["web_search", "web_fetch"],
        ...(repo.mode === "client"
          ? {
              session_snapshot: prep.session_snapshot,
              base_revision: prep.base_revision ?? 0
            }
          : {})
      });
      await repo.recordPendingRun(
        dispatched.session_id,
        dispatched.run_id,
        prep.base_revision ?? 0,
        {
          message,
          images: wireImages.length > 0 ? wireImages : undefined,
          createdAt: optimisticCreatedAt,
          reasoningEffort: currentState.reasoningEffort,
          title: optimisticTitle,
          preview: optimisticPreview
        }
      );
      // The run is accepted by the server either way. If the user is now
      // looking at another session, do not hijack the view or attach its
      // stream there: switching back reloads the detail and follows the run.
      if (sendGeneration !== sessionGenerationRef.current) {
        return;
      }
      const latestStore = sessionState();
      latestStore.setActiveSessionId(dispatched.session_id);
      writeStoredActiveSessionId(dispatched.session_id);
      syncChatUrl(dispatched.session_id, { replace: true });
      latestStore.setActiveSessionStatus(dispatched.status);
      startStream(dispatched.session_id, dispatched.run_id);
      await loadSessionList(dispatched.session_id, { preserveStreamState: true });
    } catch (err) {
      if (sendGeneration !== sessionGenerationRef.current) {
        // The user already moved on: roll back only this session's optimistic
        // sidebar row and leave the current session's composer untouched.
        const previousRow = previousSessions.find((item) => item.session_id === sessionId);
        sessionState().setSessions((sessions) =>
          previousRow
            ? sessions.map((item) => (item.session_id === sessionId ? previousRow : item))
            : sessions.filter((item) => item.session_id !== sessionId)
        );
        return;
      }
      const store = sessionState();
      appState().setInputValue(message);
      appState().setPendingImages(rawImages);
      store.setActiveSessionId(previousSessionId);
      writeStoredActiveSessionId(previousSessionId);
      syncChatUrl(previousSessionId, { replace: true });
      store.setActiveSessionStatus(previousSessionStatus);
      store.setSessions(previousSessions);
      resetRunView();
      runState().setActiveRunId(previousRunId);
      feedState().setFeed(previousFeed);
      pushError(toUserErrorText(err, "发送失败，请稍后重试。"));
    } finally {
      sessionState().setSending(false);
    }
  }

  function quickAsk(prompt: string): void {
    const app = appState();
    app.navigate({ view: "chat", sessionId: sessionState().activeSessionId });
    app.setInputValue(prompt);
    app.setSidebarOpen(false);
  }

  // Entries outside the chat view (e.g. an arcade detail) must not drop their
  // prompt into whichever session happened to be active; start clean.
  function prefillNewSession(prompt: string): void {
    startNewSession();
    appState().setInputValue(prompt);
  }

  async function removeSession(sessionId: string): Promise<void> {
    const currentState = sessionState();
    if (currentState.deletingSessionId || currentState.sending) {
      return;
    }

    const ok = window.confirm("确认删除这个历史会话吗？");
    if (!ok) {
      return;
    }

    currentState.setDeletingSessionId(sessionId);
    // Deleting the open session: show the start panel right away, not after the request.
    const wasActive = currentState.activeSessionId === sessionId;
    if (wasActive) {
      startNewSession({ replace: true });
    }

    try {
      const repo = await getRepo();
      await repo.deleteSession(sessionId);
    } catch (err) {
      sessionState().setDeletingSessionId(null);
      window.alert(`删除会话失败：${toUserErrorText(err, "请稍后重试。")}`);
      return;
    }

    // Update from local state instead of re-listing: the list request is the
    // slowest one and nothing else changed.
    detailCacheRef.current.delete(sessionId);
    const store = sessionState();
    store.setSessions(store.sessions.filter((item) => item.session_id !== sessionId));
    store.setDeletingSessionId(null);
  }

  function applySessionPin(sessionId: string, pinnedAt: string | null): void {
    sessionState().setSessions((sessions) =>
      sessions.map((item) => (item.session_id === sessionId ? { ...item, pinned_at: pinnedAt } : item))
    );
  }

  // Pin state is owned by the active repository (server or IndexedDB): update
  // optimistically, then settle with the persisted timestamp.
  async function toggleSessionPin(sessionId: string): Promise<void> {
    if (pinRequestsRef.current.has(sessionId)) {
      return;
    }
    const session = sessionState().sessions.find((item) => item.session_id === sessionId);
    if (!session) {
      return;
    }
    const pinned = !session.pinned_at;
    const previousPinnedAt = session.pinned_at ?? null;
    pinRequestsRef.current.add(sessionId);
    applySessionPin(sessionId, pinned ? new Date().toISOString() : null);
    try {
      const repo = await getRepo();
      const updated = await repo.setSessionPinned(sessionId, pinned);
      applySessionPin(sessionId, updated.pinned_at ?? null);
    } catch (err) {
      applySessionPin(sessionId, previousPinnedAt);
      pushError(toUserErrorText(err, pinned ? "置顶会话失败，请稍后重试。" : "取消置顶失败，请稍后重试。"));
    } finally {
      pinRequestsRef.current.delete(sessionId);
    }
  }

  async function exportSessionMarkdown(sessionId: string): Promise<void> {
    if (exportRequestsRef.current.has(sessionId)) {
      return;
    }
    exportRequestsRef.current.add(sessionId);
    sessionState().setExportingSessionId(sessionId);
    try {
      const repo = await getRepo();
      const { markdown, filename } = await repo.exportMarkdown(sessionId);
      triggerMarkdownDownload(markdown, filename);
    } catch (err) {
      pushError(toUserErrorText(err, "导出 Markdown 失败，请稍后重试。"));
    } finally {
      exportRequestsRef.current.delete(sessionId);
      if (sessionState().exportingSessionId === sessionId) {
        sessionState().setExportingSessionId(null);
      }
    }
  }

  function selectSession(sessionId: string, options: { syncUrl?: boolean } = {}): void {
    sessionGenerationRef.current += 1;
    const app = appState();
    app.clearPendingImages();
    app.navigate({ view: "chat", sessionId }, { syncUrl: options.syncUrl });
    app.setSidebarOpen(false);
    const store = sessionState();
    const cached = detailCacheRef.current.get(sessionId);
    if (cached && !isRunActive(cached)) {
      // Show the last known content now, then revalidate quietly.
      applySessionDetail(sessionId, cached, { reconnectStream: false });
      void loadSession(sessionId, { preserveStreamState: true });
      return;
    }
    // Respond to the click immediately instead of keeping the old chat on screen.
    store.setActiveSessionId(sessionId);
    feedState().resetFeed();
    resetRunView();
    void loadSession(sessionId);
  }

  // Browser back/forward changes the route without going through the actions
  // above; make the chat state follow the URL again.
  function applyRouteFromUrl(route: AppRoute): void {
    if (route.view !== "chat") {
      return;
    }
    const sessionId = route.sessionId ?? null;
    if (!sessionId) {
      if (sessionState().activeSessionId) {
        startNewSession({ syncUrl: false });
      }
      return;
    }
    if (sessionState().activeSessionId !== sessionId) {
      selectSession(sessionId, { syncUrl: false });
    }
  }

  return {
    currentCity: clientLocation?.city?.trim() || "南京",
    openChatView,
    openArcadesView,
    startNewSession,
    submitChat,
    quickAsk,
    prefillNewSession,
    removeSession,
    selectSession,
    toggleSessionPin,
    exportSessionMarkdown,
    applyRouteFromUrl
  };
}
