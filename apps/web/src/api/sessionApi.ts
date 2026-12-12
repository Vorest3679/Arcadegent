import type {
  ChatRequest,
  ChatSessionDetail,
  ChatSessionDispatch,
  ChatSessionSummary
} from "../types";
import { assertChatSessionDetail } from "../lib/session/schema";
import { buildUrl, deleteJson, fetchJson, postJson, putJson } from "./http";

export async function dispatchChatSession(payload: ChatRequest): Promise<ChatSessionDispatch> {
  return postJson<ChatSessionDispatch>("/api/chat/sessions", payload);
}

export async function cancelChatSession(
  sessionId: string,
  runId: string,
  clientId?: string
): Promise<ChatSessionDetail> {
  const detail = await postJson<unknown>(
    `/api/chat/sessions/${encodeURIComponent(sessionId)}/runs/${encodeURIComponent(runId)}/cancel`,
    {},
    { client_id: clientId }
  );
  return assertChatSessionDetail(detail);
}

export function buildChatStreamUrl(sessionId: string, runId: string, afterId?: number, clientId?: string): string {
  return buildUrl(`/api/stream/${encodeURIComponent(sessionId)}`, {
    run_id: runId,
    client_id: clientId,
    last_event_id: typeof afterId === "number" ? afterId : undefined
  });
}

export async function listChatSessions(limit = 40, clientId?: string): Promise<ChatSessionSummary[]> {
  return fetchJson<ChatSessionSummary[]>(buildUrl("/api/chat/sessions", { limit, client_id: clientId }));
}

export async function getChatSession(sessionId: string, clientId?: string): Promise<ChatSessionDetail> {
  const detail = await fetchJson<unknown>(
    buildUrl(`/api/chat/sessions/${encodeURIComponent(sessionId)}`, { client_id: clientId })
  );
  return assertChatSessionDetail(detail);
}

export async function deleteChatSession(sessionId: string, clientId?: string): Promise<void> {
  return deleteJson(`/api/chat/sessions/${encodeURIComponent(sessionId)}`, { client_id: clientId });
}

// Pin state lives on the server; the response is the updated summary, whose
// `pinned_at` the caller uses to settle the optimistic update.
export async function setChatSessionPinned(
  sessionId: string,
  pinned: boolean,
  clientId?: string
): Promise<ChatSessionSummary> {
  return putJson<ChatSessionSummary>(
    `/api/chat/sessions/${encodeURIComponent(sessionId)}/pin`,
    { pinned },
    { client_id: clientId }
  );
}

