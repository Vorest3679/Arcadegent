// User-facing error copy. Technical messages from the browser, HTTP layer or
// the model provider stay out of the UI; unsupported English errors fall back
// to the caller's Chinese description.

const HAS_CJK = /[\u3400-\u9fff\uf900-\ufaff]/;

const KNOWN_ERROR_COPY: ReadonlyArray<readonly [RegExp, string]> = [
  [
    /failed to fetch|networkerror|network error|load failed|err_internet_disconnected|err_network_changed/i,
    "网络连接失败，请检查网络后重试。"
  ],
  [/timed?\s*out|etimedout|timeout/i, "请求超时，请稍后重试。"],
  [/abort|cancell?ed/i, "请求已取消。"],
  [/rate\s*limit|too many requests|\b429\b/i, "请求过于频繁，请稍后再试。"],
  [/unauthorized|invalid api key|authentication failed|\b401\b/i, "服务认证失败，请联系管理员检查配置。"],
  [/forbidden|\b403\b/i, "没有权限执行此操作。"],
  [/not found|\b404\b/i, "请求的资源不存在或已被删除。"],
  [/validation|unprocessable|\b422\b/i, "请求参数格式不正确。"],
  [/internal server error|\b500\b/i, "服务暂时不可用，请稍后重试。"],
  [/bad gateway|\b502\b/i, "服务网关异常，请稍后重试。"],
  [/service unavailable|overloaded|\b503\b/i, "服务繁忙，请稍后重试。"],
  [/gateway timeout|\b504\b/i, "服务响应超时，请稍后重试。"],
  [/repeated_tool_call/i, "同一工具连续重复调用次数过多，已强制中断。"],
  [/step_timeout/i, "单步调用超时，已强制打断，请稍后重试。"],
  [/context length|maximum context|token limit/i, "请求内容过长，请缩短后重试。"],
  [
    /provider_not_configured|disabled or missing api key/i,
    "当前尚未配置可用的模型服务，请联系管理员检查配置。"
  ],
  [/provider error|model error|completion failed/i, "模型服务暂时不可用，请稍后重试。"]
];

/** Turns a raw technical error into copy a Simplified-Chinese reader can act on. */
export function localizeErrorMessage(raw: string, fallback: string): string {
  const text = raw.trim();
  if (!text) {
    return fallback;
  }
  // Messages that already carry a Chinese explanation (backend or client) are
  // kept as-is: they are the most specific description we have.
  if (HAS_CJK.test(text)) {
    return text;
  }
  for (const [pattern, copy] of KNOWN_ERROR_COPY) {
    if (pattern.test(text)) {
      return copy;
    }
  }
  return fallback;
}

/** Localizes any thrown value; use the context fallback when nothing is known. */
export function toUserErrorText(error: unknown, fallback: string): string {
  if (error instanceof Error) {
    return localizeErrorMessage(error.message, fallback);
  }
  if (typeof error === "string") {
    return localizeErrorMessage(error, fallback);
  }
  return fallback;
}
