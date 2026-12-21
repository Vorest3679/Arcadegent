import type {
  ChatRequest,
  ChatSessionDetail,
  ChatSessionDispatch,
  ChatSessionSummary
} from "../types";
import { assertChatSessionDetail } from "../lib/session/schema";
import { HttpStatusError, buildUrl, deleteJson, fetchJson, postJson, putJson } from "./http";

export type ChatConfig = {
  web_fetch_enabled: boolean;
  web_search_enabled?: boolean;
};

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

