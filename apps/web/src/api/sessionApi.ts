import type {
  AppCapabilities,
  ChatConfig,
  ChatRequest,
  ChatSessionDetail,
  ChatSessionDispatch,
  ChatSessionSummary,
  ClientSessionCheckpoint
} from "../types";
import { assertChatSessionDetail } from "../lib/session/schema";
import {
  HttpStatusError,
  buildUrl,
  deleteJson,
  fetchJson,
  fetchTextResponse,
  postJson,
  putJson
} from "./http";

export type { AppCapabilities, ChatConfig };

const CAPABILITIES_RETRY_DELAYS_MS: readonly number[] = [250, 750];
const VALID_SESSION_STORAGE_MODES = new Set(["client", "memory", "supabase"]);

let capabilitiesRequest: Promise<AppCapabilities> | null = null;

function isValidCapabilities(value: unknown): value is AppCapabilities {
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    return false;
  }
  const record = value as Record<string, unknown>;
  return (
    typeof record.session_storage === "string" &&
    VALID_SESSION_STORAGE_MODES.has(record.session_storage) &&
    typeof record.llm_configured === "boolean" &&
    typeof record.amap_configured === "boolean"
  );
}

async function fetchCapabilitiesWithRetry(): Promise<AppCapabilities> {
  const url = buildUrl("/api/capabilities");
  let lastError: unknown = null;
  for (let attempt = 0; attempt <= CAPABILITIES_RETRY_DELAYS_MS.length; attempt += 1) {
    try {
      const payload = await fetchJson<unknown>(url);
      if (!isValidCapabilities(payload)) {
        throw new Error("服务返回了无法识别的能力配置。");
      }
      return payload;
    } catch (error) {
      lastError = error;
      if (attempt < CAPABILITIES_RETRY_DELAYS_MS.length) {
        await new Promise((resolve) => window.setTimeout(resolve, CAPABILITIES_RETRY_DELAYS_MS[attempt]));
      }
    }
  }
  const suffix =
    lastError instanceof HttpStatusError ? `（HTTP ${lastError.status}）` : "";
  throw new Error(`无法确认服务端会话存储模式${suffix}，请检查网络或刷新页面重试。`);
}

export function resetCapabilitiesCache(): void {
  capabilitiesRequest = null;
}

// Cached once succeeded; retries transient failures and fails explicitly rather
// than silently falling back to an incompatible storage mode.
export function getCapabilities(): Promise<AppCapabilities> {
  if (!capabilitiesRequest) {
    capabilitiesRequest = fetchCapabilitiesWithRetry().catch((error) => {
      capabilitiesRequest = null;
      throw error;
    });
  }
  return capabilitiesRequest;
}

let chatConfigRequest: Promise<ChatConfig> | null = null;

// Cached per page load; a failed probe is retried on the next composer mount.
export function getChatConfig(): Promise<ChatConfig> {
  if (!chatConfigRequest) {
    chatConfigRequest = fetchJson<ChatConfig>(buildUrl("/api/chat/config")).catch((error) => {
      chatConfigRequest = null;
      throw error;
    });
  }
  return chatConfigRequest;
}

let identityPromise: Promise<void> | null = null;

export async function ensureChatIdentity(): Promise<void> {
  if (!identityPromise) {
    identityPromise = postJson<{ authenticated: boolean }>("/api/chat/identity", {})
      .then(() => undefined)
      .catch((error) => {
        identityPromise = null;
        throw error;
      });
  }
  return identityPromise;
}

async function withIdentityRetry<T>(run: () => Promise<T>): Promise<T> {
  await ensureChatIdentity();
  try {
    return await run();
  } catch (error) {
    if (error instanceof HttpStatusError && error.status === 401) {
      identityPromise = null;
      await ensureChatIdentity();
      return run();
    }
    throw error;
  }
}

export async function dispatchChatSession(payload: ChatRequest): Promise<ChatSessionDispatch> {
  return withIdentityRetry(() => postJson<ChatSessionDispatch>("/api/chat/sessions", payload));
}

export async function getRunCheckpoint(
  sessionId: string,
  runId: string
): Promise<ClientSessionCheckpoint> {
  const checkpoint = await withIdentityRetry(() =>
    fetchJson<ClientSessionCheckpoint>(
      buildUrl(
        `/api/chat/sessions/${encodeURIComponent(sessionId)}/runs/${encodeURIComponent(runId)}/checkpoint`
      )
    )
  );
  assertChatSessionDetail(checkpoint.detail);
  return checkpoint;
}

export async function ackRunCheckpoint(sessionId: string, runId: string): Promise<void> {
  try {
    await withIdentityRetry(() =>
      deleteJson(
        `/api/chat/sessions/${encodeURIComponent(sessionId)}/runs/${encodeURIComponent(runId)}/checkpoint`
      )
    );
  } catch (error) {
    if (error instanceof HttpStatusError && error.status === 404) {
      return;
    }
    throw error;
  }
}

export async function cancelChatSession(
  sessionId: string,
  runId: string
): Promise<ChatSessionDetail> {
  const detail = await withIdentityRetry(() =>
    postJson<unknown>(
      `/api/chat/sessions/${encodeURIComponent(sessionId)}/runs/${encodeURIComponent(runId)}/cancel`,
      {}
    )
  );
  return assertChatSessionDetail(detail);
}

export function buildChatStreamUrl(sessionId: string, runId: string, afterId?: number): string {
  return buildUrl(`/api/stream/${encodeURIComponent(sessionId)}`, {
    run_id: runId,
    last_event_id: typeof afterId === "number" ? afterId : undefined
  });
}

export async function listChatSessions(limit = 40): Promise<ChatSessionSummary[]> {
  return withIdentityRetry(() =>
    fetchJson<ChatSessionSummary[]>(buildUrl("/api/chat/sessions", { limit }))
  );
}

export async function listLegacySessions(limit = 60): Promise<ChatSessionSummary[]> {
  return withIdentityRetry(() =>
    fetchJson<ChatSessionSummary[]>(buildUrl("/api/chat/legacy-sessions", { limit }))
  );
}

export async function getLegacySession(sessionId: string): Promise<ClientSessionCheckpoint> {
  const checkpoint = await withIdentityRetry(() =>
    fetchJson<ClientSessionCheckpoint>(
      buildUrl(`/api/chat/legacy-sessions/${encodeURIComponent(sessionId)}`)
    )
  );
  assertChatSessionDetail(checkpoint.detail);
  return checkpoint;
}

export async function getChatSession(sessionId: string): Promise<ChatSessionDetail> {
  const detail = await withIdentityRetry(() =>
    fetchJson<unknown>(buildUrl(`/api/chat/sessions/${encodeURIComponent(sessionId)}`))
  );
  return assertChatSessionDetail(detail);
}

export async function deleteChatSession(sessionId: string): Promise<void> {
  return withIdentityRetry(() =>
    deleteJson(`/api/chat/sessions/${encodeURIComponent(sessionId)}`)
  );
}

// Pin state lives on the server; the response is the updated summary, whose
// `pinned_at` the caller uses to settle the optimistic update.
export async function setChatSessionPinned(
  sessionId: string,
  pinned: boolean
): Promise<ChatSessionSummary> {
  return withIdentityRetry(() =>
    putJson<ChatSessionSummary>(
      `/api/chat/sessions/${encodeURIComponent(sessionId)}/pin`,
      { pinned }
    )
  );
}

function parseFilenameFromDisposition(disposition: string | null, fallback: string): string {
  if (!disposition) {
    return fallback;
  }
  const match = /filename="([^"]+)"/i.exec(disposition);
  return match?.[1]?.trim() || fallback;
}

export async function exportChatSessionMarkdown(
  sessionId: string
): Promise<{ markdown: string; filename: string }> {
  const fallback = `arcadegent-session-${sessionId}.md`;
  const { text, headers } = await withIdentityRetry(() =>
    fetchTextResponse(
      buildUrl(`/api/chat/sessions/${encodeURIComponent(sessionId)}/export`, {
        format: "markdown"
      })
    )
  );
  return {
    markdown: text,
    filename: parseFilenameFromDisposition(headers.get("content-disposition"), fallback)
  };
}

