import type {
  ChatHistoryTurn,
  ChatImageAttachment,
  ChatSessionDetail,
  ChatSessionUsage,
  ChatTurnStep,
  ClientSessionStateSnapshot
} from "../../types";

const ROLE_HEADINGS: Record<string, string> = {
  user: "User",
  assistant: "Assistant",
  tool: "Tool"
};

function utcNowIso(): string {
  return new Date().toISOString().replace(/\.\d{3}Z$/, "Z");
}

function formatImageSize(sizeBytes?: number | null): string | null {
  if (typeof sizeBytes !== "number" || sizeBytes <= 0) {
    return null;
  }
  if (sizeBytes >= 1024 * 1024) {
    return `${(sizeBytes / (1024 * 1024)).toFixed(1)} MB`;
  }
  return `${Math.max(1, Math.round(sizeBytes / 1024))} KB`;
}

function renderImages(images?: ChatImageAttachment[]): string[] {
  if (!images || images.length === 0) {
    return [];
  }
  const rendered: string[] = [];
  images.forEach((image, index) => {
    const label = image.name || `image-${index + 1}`;
    if (image.url && image.url.toLowerCase().startsWith("https://")) {
      rendered.push(`- Image: [${label}](${image.url})`);
      return;
    }
    const details = [image.mime_type, formatImageSize(image.size_bytes)].filter(Boolean);
    const suffix = details.length > 0 ? ` (${details.join(", ")})` : "";
    rendered.push(`- Image attachment: \`${label}\`${suffix}`);
  });
  return rendered;
}

function renderSteps(steps?: ChatTurnStep[]): string[] {
  if (!steps || steps.length === 0) {
    return [];
  }
  const rendered: string[] = [];
  for (const step of steps) {
    if (step.kind === "tool") {
      const agent = step.agent || "unknown";
      rendered.push(`- Tool \`${step.name}\` — ${step.status} (agent: ${agent})`);
    } else if (step.kind === "text") {
      const agent = step.agent || "agent";
      const quoted = step.content
        .split(/\r?\n/)
        .map((line) => (line ? `  > ${line}` : "  >"))
        .join("\n");
      rendered.push(`- Intermediate text (agent: ${agent}):\n${quoted}`);
    }
    // Compaction steps are internal memory operations and omitted from exports.
  }
  return rendered;
}

function renderTurn(turn: ChatHistoryTurn): string[] {
  const lines: string[] = [];
  if (turn.role === "tool") {
    const toolName = turn.name || "unknown";
    lines.push(`## Tool: \`${toolName}\``);
  } else {
    const heading = ROLE_HEADINGS[turn.role] ?? `${turn.role[0]?.toUpperCase() ?? ""}${turn.role.slice(1)}`;
    lines.push(`## ${heading}`);
  }
  const content = turn.content.replace(/^\n+|\n+$/g, "");
  if (content) {
    lines.push("", content);
  }
  const imageLines = renderImages(turn.images);
  if (imageLines.length > 0) {
    lines.push("", ...imageLines);
  }
  const stepLines = renderSteps(turn.steps);
  if (stepLines.length > 0) {
    lines.push("", "### Steps", "", ...stepLines);
  }
  return lines;
}

function nonnegInt(raw: unknown): number {
  if (typeof raw !== "number" || !Number.isFinite(raw) || raw <= 0) {
    return 0;
  }
  return Math.trunc(raw);
}

function formatInt(value: number): string {
  return value.toLocaleString("en-US");
}

export function extractSessionUsage(
  state: ClientSessionStateSnapshot | null | undefined
): ChatSessionUsage | null {
  const memory = state?.working_memory;
  if (!memory || typeof memory !== "object" || Array.isArray(memory)) {
    return null;
  }
  const raw = (memory as Record<string, unknown>).usage_totals;
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
    return null;
  }
  const totals = raw as Record<string, unknown>;
  const calls = nonnegInt(totals.calls);
  const inputTokens = nonnegInt(totals.input_tokens);
  const outputTokens = nonnegInt(totals.output_tokens);
  const cachedInputTokens = nonnegInt(totals.cached_input_tokens);
  const reasoningTokens = nonnegInt(totals.reasoning_tokens);
  const totalTokens = inputTokens + outputTokens;
  if (calls === 0 && totalTokens === 0 && cachedInputTokens === 0 && reasoningTokens === 0) {
    return null;
  }
  const cacheHitRate =
    inputTokens > 0
      ? Math.round(Math.min(1, cachedInputTokens / inputTokens) * 10000) / 10000
      : null;
  return {
    calls,
    input_tokens: inputTokens,
    output_tokens: outputTokens,
    cached_input_tokens: cachedInputTokens,
    reasoning_tokens: reasoningTokens,
    total_tokens: totalTokens,
    cache_hit_rate: cacheHitRate
  };
}

function renderUsageLines(usage: ChatSessionUsage | null | undefined): string[] {
  if (!usage) {
    return [];
  }
  const lines: string[] = [];
  if (usage.calls > 0) {
    lines.push(`- LLM calls: ${usage.calls}`);
  }
  if (usage.total_tokens > 0) {
    const parts = [`${formatInt(usage.input_tokens)} input`, `${formatInt(usage.output_tokens)} output`];
    if (usage.reasoning_tokens > 0) {
      parts.push(`${formatInt(usage.reasoning_tokens)} reasoning`);
    }
    lines.push(`- Tokens: ${formatInt(usage.total_tokens)} total (${parts.join(" / ")})`);
  }
  if (usage.cache_hit_rate !== null && usage.input_tokens > 0) {
    lines.push(
      `- Cache hit rate: ${(usage.cache_hit_rate * 100).toFixed(1)}% ` +
        `(${formatInt(usage.cached_input_tokens)} / ${formatInt(usage.input_tokens)} cached input tokens)`
    );
  }
  return lines;
}

// Mirrors backend `render_session_markdown` so local-storage and server-storage
// exports produce an identical, portable Markdown transcript.
export function renderSessionDetailMarkdown(
  detail: ChatSessionDetail,
  title: string,
  options?: { exportedAt?: string; usage?: ChatSessionUsage | null }
): string {
  const safeTitle = title.trim() || "New chat";
  const exportedAt = options?.exportedAt ?? utcNowIso();
  const lines: string[] = [
    `# ${safeTitle}`,
    "",
    `- Session ID: \`${detail.session_id}\``,
    `- Status: \`${detail.status}\``,
    `- Intent: \`${detail.intent}\``,
    `- Active subagent: \`${detail.active_subagent}\``,
    `- Created at: \`${detail.created_at}\``,
    `- Updated at: \`${detail.updated_at}\``,
    `- Exported at: \`${exportedAt}\``,
    `- Turns: ${detail.turn_count}`,
    ...renderUsageLines(options?.usage)
  ];
  for (const turn of detail.turns) {
    lines.push("");
    lines.push(...renderTurn(turn));
  }
  return `${lines.join("\n")}\n`;
}

export function triggerMarkdownDownload(markdown: string, filename: string): void {
  const safeFilename = filename.endsWith(".md") ? filename : `${filename}.md`;
  const blob = new Blob([markdown], { type: "text/markdown;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = safeFilename;
  anchor.style.display = "none";
  document.body.appendChild(anchor);
  try {
    anchor.click();
  } finally {
    anchor.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
}
