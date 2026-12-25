export type QueryParams = Record<string, string | number | boolean | undefined | null>;

export class HttpStatusError extends Error {
  readonly status: number;
  readonly code?: string;

  constructor(status: number, message: string, code?: string) {
    super(message);
    this.name = "HttpStatusError";
    this.status = status;
    this.code = code;
  }
}

function resolveApiBase(): string {
  const fallback = typeof window !== "undefined" ? window.location.origin : "http://localhost:8000";
  const configured = import.meta.env.VITE_API_BASE?.trim();
  if (!configured) {
    return fallback;
  }
  if (/^https?:\/\//i.test(configured) || configured.startsWith("/")) {
    return new URL(configured, fallback).toString();
  }
  return `http://${configured}`;
}

const API_BASE = resolveApiBase();

// Copy shown to readers of Simplified Chinese; raw error bodies stay in logs.
const HTTP_STATUS_COPY: Readonly<Record<number, string>> = {
  400: "请求参数有误，请检查后重试。",
  401: "服务认证失败，请联系管理员检查配置。",
  403: "没有权限执行此操作。",
  404: "请求的资源不存在或已被删除。",
  405: "请求方式不被支持。",
  408: "请求超时，请稍后重试。",
  409: "当前状态无法完成此操作，请刷新后重试。",
  412: "请求状态已变化，请刷新后重试。",
  413: "请求内容过大，请精简后重试。",
  415: "请求格式不被支持。",
  422: "请求参数格式不正确。",
  429: "请求过于频繁，请稍后再试。",
  500: "服务暂时不可用，请稍后重试。",
  501: "服务暂不支持该操作。",
  502: "服务网关异常，请稍后重试。",
  503: "服务暂时不可用，请稍后重试。",
  504: "服务响应超时，请稍后重试。"
};

// Backend details we know how to phrase for end users.
const KNOWN_DETAIL_COPY: ReadonlyArray<readonly [RegExp, string]> = [
  [/^session '.+' is currently running$/i, "会话仍在处理中，请稍后再试。"],
  [/^run '.+' of session '.+' not found$/i, "请求的执行记录不存在。"],
  [/^session '.+' not found$/i, "会话不存在或已删除。"],
  [/^arcade \d+ not found$/i, "机厅不存在。"],
  [/^province_code or country_code is required$/i, "缺少省份或国家参数。"],
  [/^not found$/i, "请求的资源不存在或已被删除。"],
  [/^method not allowed$/i, "请求方式不被支持。"],
  [/^validation error$/i, "请求参数格式不正确。"],
  [/^internal server error$/i, "服务暂时不可用，请稍后重试。"],
  [/^bad gateway$/i, "服务网关异常，请稍后重试。"],
  [/^(service unavailable|temporarily unavailable)$/i, "服务暂时不可用，请稍后重试。"],
  [/^(gateway timeout|timeout)$/i, "服务响应超时，请稍后重试。"]
];

function describeDetail(detail: unknown): string | null {
  if (typeof detail === "string") {
    const text = detail.trim();
    if (!text) {
      return null;
    }
    // The backend may already return actionable Chinese copy.
    if (/[\u3400-\u9fff\uf900-\ufaff]/.test(text)) {
      return text;
    }
    for (const [pattern, copy] of KNOWN_DETAIL_COPY) {
      if (pattern.test(text)) {
        return copy;
      }
    }
    return null;
  }
  // FastAPI validation errors are arrays of field-level English messages.
  if (Array.isArray(detail)) {
    return "请求参数格式不正确。";
  }
  if (detail && typeof detail === "object" && "message" in detail) {
    return describeDetail((detail as { message?: unknown }).message);
  }
  return null;
}

function readDetail(text: string): string | null {
  const trimmed = text.trim();
  if (!trimmed) {
    return null;
  }
  if (trimmed.startsWith("{") || trimmed.startsWith("[")) {
    try {
      const body = JSON.parse(trimmed) as unknown;
      if (body && typeof body === "object" && !Array.isArray(body) && "detail" in body) {
        return describeDetail((body as { detail?: unknown }).detail);
      }
      return describeDetail(body);
    } catch {
      return null;
    }
  }
  return describeDetail(trimmed);
}

function readErrorCode(text: string): string | undefined {
  const trimmed = text.trim();
  if (!trimmed.startsWith("{")) {
    return undefined;
  }
  try {
    const body = JSON.parse(trimmed) as unknown;
    if (body && typeof body === "object" && !Array.isArray(body)) {
      const code = (body as { code?: unknown }).code;
      if (typeof code === "string" && code.trim()) {
        return code.trim();
      }
    }
  } catch {
    return undefined;
  }
  return undefined;
}

function httpFailureMessage(status: number, text: string): string {
  return readDetail(text) ?? HTTP_STATUS_COPY[status] ?? "请求失败，请稍后重试。";
}

function describeFetchFailure(error: unknown): string {
  if (typeof DOMException !== "undefined" && error instanceof DOMException && error.name === "AbortError") {
    return "请求已取消。";
  }
  const raw = error instanceof Error ? error.message : "";
  if (/abort|cancell?ed/i.test(raw)) {
    return "请求已取消。";
  }
  if (/timeout|timed out/i.test(raw)) {
    return "请求超时，请稍后重试。";
  }
  return "网络连接失败，请检查网络后重试。";
}

async function sendRequest(url: string, init?: RequestInit): Promise<Response> {
  try {
    return await fetch(url, { credentials: "include", ...init });
  } catch (error) {
    throw new Error(describeFetchFailure(error));
  }
}

function logFailure(status: number, requestLabel: string): void {
  // Keep diagnostics in development; never show API paths or query identifiers in the UI.
  if (import.meta.env.DEV) {
    console.warn(`[Arcadegent] HTTP ${status}: ${requestLabel.split("?")[0]}`);
  }
}

export function buildUrl(path: string, query?: QueryParams): string {
  const url = new URL(path, API_BASE);
  if (query) {
    Object.entries(query).forEach(([key, value]) => {
      if (value !== undefined && value !== null && `${value}`.length > 0) {
        url.searchParams.set(key, String(value));
      }
    });
  }
  return url.toString();
}

export async function parseJsonResponse<T>(resp: Response, requestLabel: string): Promise<T> {
  const contentType = resp.headers.get("content-type")?.toLowerCase() ?? "";
  const text = await resp.text();

  if (!resp.ok) {
    logFailure(resp.status, requestLabel);
    throw new HttpStatusError(resp.status, httpFailureMessage(resp.status, text), readErrorCode(text));
  }

  if (!contentType.includes("application/json")) {
    logFailure(resp.status, requestLabel);
    throw new Error("服务返回了无法识别的数据，请稍后重试。");
  }

  try {
    return JSON.parse(text) as T;
  } catch {
    logFailure(resp.status, requestLabel);
    throw new Error("服务返回的数据格式异常，请稍后重试。");
  }
}

export async function fetchJson<T>(url: string): Promise<T> {
  const resp = await sendRequest(url);
  return parseJsonResponse<T>(resp, url);
}

export async function fetchTextResponse(url: string): Promise<{ text: string; headers: Headers }> {
  const resp = await sendRequest(url);
  const text = await resp.text();
  if (!resp.ok) {
    logFailure(resp.status, url);
    throw new HttpStatusError(resp.status, httpFailureMessage(resp.status, text), readErrorCode(text));
  }
  return { text, headers: resp.headers };
}

export async function postJson<T>(
  path: string,
  payload: unknown,
  query?: QueryParams
): Promise<T> {
  const resp = await sendRequest(buildUrl(path, query), {
    method: "POST",
    headers: {
      "Content-Type": "application/json"
    },
    body: JSON.stringify(payload)
  });
  return parseJsonResponse<T>(resp, path);
}

export async function postForm<T>(
  path: string,
  form: FormData,
  options?: { signal?: AbortSignal }
): Promise<T> {
  const resp = await sendRequest(buildUrl(path), {
    method: "POST",
    body: form,
    signal: options?.signal
  });
  return parseJsonResponse<T>(resp, path);
}

export async function putJson<T>(
  path: string,
  payload: unknown,
  query?: QueryParams
): Promise<T> {
  const resp = await sendRequest(buildUrl(path, query), {
    method: "PUT",
    headers: {
      "Content-Type": "application/json"
    },
    body: JSON.stringify(payload)
  });
  return parseJsonResponse<T>(resp, path);
}

export async function deleteJson(
  path: string,
  query?: QueryParams
): Promise<void> {
  const resp = await sendRequest(buildUrl(path, query), { method: "DELETE" });
  if (!resp.ok) {
    logFailure(resp.status, path);
    const text = await resp.text().catch(() => "");
    throw new HttpStatusError(resp.status, httpFailureMessage(resp.status, text), readErrorCode(text));
  }
}
