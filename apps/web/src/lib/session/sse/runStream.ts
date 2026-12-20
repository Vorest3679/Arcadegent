import type { ChatRunStatus, ChatStreamEnvelope } from "../../../types";
import { isStreamEnvelope } from "../schema";

// Subscribes to the event stream of one run. Owns the transport concerns:
// envelope checks, cursor de-duplication, bounded reconnects and assembling
// `assistant.token` deltas per output_id. Business events pass through as-is.

const TERMINAL_STATUSES: ReadonlySet<ChatRunStatus> = new Set(["completed", "failed", "cancelled"]);

// Wait before each reconnect attempt: 1s, 4s, 15s, 30s, 60s (about two minutes
// in total). Long enough for a brief network drop or a quiet stretch between
// model chunks to recover before the client gives up and cancels the run.
export const RUN_STREAM_RETRY_DELAYS_MS: readonly number[] = [1000, 4000, 15000, 30000, 60000];
export const RUN_STREAM_MAX_RETRIES = RUN_STREAM_RETRY_DELAYS_MS.length;

export type RunStreamHandlers = {
  onEvent(envelope: ChatStreamEnvelope): void;
  onText(outputId: string, text: string, delta: string): void;
  // A new output_id arrived; the previous output is final from here on.
  onOutputSealed(outputId: string, text: string): void;
  onState(status: ChatRunStatus): void;
  // The server skipped events up to the reset id and supplied the full text
  // of every output up to that point: `snapshot` replaces the local assembly.
  onReset(snapshot: Array<[string, string]>): void;
  onConnection(connected: boolean): void;
  onRetry(attempt: number, maxRetries: number): void;
  onGiveUp(): void;
};

export type RunStream = {
  close(): void;
};

export function isTerminalRunStatus(status: ChatRunStatus | null | undefined): boolean {
  return status ? TERMINAL_STATUSES.has(status) : false;
}

// `stream.reset` carries `outputs: { output_id: full text }` covering the
// skipped events; a missing or malformed map degrades to an empty snapshot.
function resetSnapshot(data: Record<string, unknown>): Array<[string, string]> {
  const outputs = data.outputs;
  if (typeof outputs !== "object" || outputs === null || Array.isArray(outputs)) {
    return [];
  }
  return Object.entries(outputs).filter(
    (entry): entry is [string, string] => typeof entry[1] === "string"
  );
}

function parseEnvelope(raw: string, sessionId: string, runId: string): ChatStreamEnvelope | null {
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return null;
  }
  if (!isStreamEnvelope(parsed)) {
    return null;
  }
  const envelope = parsed;
  if (envelope.session_id !== sessionId || envelope.run_id !== runId) {
    return null;
  }
  return envelope;
}

export function openRunStream(options: {
  url: (afterId?: number) => string;
  sessionId: string;
  runId: string;
  handlers: RunStreamHandlers;
  maxRetries?: number;
}): RunStream {
  const { url, sessionId, runId, handlers } = options;
  const maxRetries = options.maxRetries ?? RUN_STREAM_MAX_RETRIES;

  let source: EventSource | null = null;
  let retryTimer: number | null = null;
  let lastId: number | undefined;
  let attempts = 0;
  let closed = false;
  let outputId: string | null = null;
  let outputText = "";

  function close(): void {
    closed = true;
    if (retryTimer !== null) {
      window.clearTimeout(retryTimer);
      retryTimer = null;
    }
    if (source) {
      source.close();
      source = null;
    }
  }

  function applyToken(envelope: ChatStreamEnvelope): void {
    const delta = envelope.data.delta;
    if (typeof delta !== "string" || !delta) {
      return;
    }
    const nextOutputId = envelope.output_id ?? "";
    if (outputId !== null && outputId !== nextOutputId) {
      handlers.onOutputSealed(outputId, outputText);
      outputText = "";
    }
    outputId = nextOutputId;
    outputText += delta;
    handlers.onText(nextOutputId, outputText, delta);
  }

  function handleMessage(message: MessageEvent<string>, current: EventSource): void {
    if (closed || source !== current || !message.data) {
      return;
    }
    const envelope = parseEnvelope(message.data, sessionId, runId);
    if (!envelope) {
      return;
    }
    // Replayed events after a reconnect overlap what was already delivered.
    if (lastId !== undefined && envelope.id <= lastId) {
      return;
    }
    lastId = envelope.id;
    // Count failures between delivered events, not TCP opens, so a connection
    // that keeps closing right after opening still runs out of retries.
    attempts = 0;

    if (envelope.kind === "control") {
      if (envelope.event === "stream.reset") {
        const snapshot = resetSnapshot(envelope.data);
        if (snapshot.length > 0) {
          // The snapshot covers every output up to this id. The last output may
          // still be streaming: later deltas extend its snapshot text instead of
          // starting from an empty buffer. Without a snapshot keep the local
          // assembly and append, as before.
          const last = snapshot[snapshot.length - 1];
          outputId = last[0];
          outputText = last[1];
        }
        handlers.onReset(snapshot);
        return;
      }
      if (envelope.event === "run.state" && envelope.status) {
        if (isTerminalRunStatus(envelope.status)) {
          // The terminal state is the last frame of the run.
          close();
          handlers.onConnection(false);
        }
        handlers.onState(envelope.status);
      }
      return;
    }

    if (envelope.event === "assistant.token") {
      applyToken(envelope);
    }
    handlers.onEvent(envelope);
  }

  function connect(): void {
    if (closed) {
      return;
    }
    const current = new EventSource(url(lastId), { withCredentials: true });
    source = current;

    current.onopen = () => {
      if (!closed && source === current) {
        handlers.onConnection(true);
      }
    };


    //关键：addlistener监听sse事件并处理message
    current.addEventListener("message", (event) => handleMessage(event as MessageEvent<string>, current));
    
    
    
    current.onerror = () => {
      if (closed || source !== current) {
        return;
      }
      current.close();
      source = null;
      handlers.onConnection(false);
      if (attempts >= maxRetries) {
        close();
        handlers.onGiveUp();
        return;
      }
      attempts += 1;
      handlers.onRetry(attempts, maxRetries);
      const delay =
        RUN_STREAM_RETRY_DELAYS_MS[Math.min(attempts - 1, RUN_STREAM_RETRY_DELAYS_MS.length - 1)];
      retryTimer = window.setTimeout(() => {
        retryTimer = null;
        connect();
      }, delay);
    };
  }

  connect();
  return { close };
}
