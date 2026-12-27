"""Provider adapter for OpenAI-compatible Responses / Chat Completions protocols."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from contextlib import aclosing
from dataclasses import dataclass, field, replace
from time import monotonic, perf_counter
from copy import deepcopy
from typing import Any
from uuid import uuid4
from weakref import WeakKeyDictionary

import httpx

from app.agent.llm.llm_config import LLMConfig
from app.agent.llm.provider_policy import ProviderPolicy, resolve_policy_headers
from app.agent.llm.streaming import (
    ChatStreamCollector,
    ResponsesStreamCollector,
    StreamDone,
    StreamEvent,
    TextDelta,
    parse_sse_line,
)
from app.agent._logging import get_logger, log_public_label, log_ref

logger = get_logger(__name__)


def _safe_json_loads(raw: str | bytes | None) -> dict[str, Any]:
    if raw is None:
        return {}
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return {}


ERROR_PROVIDER_ERROR = "provider_error"
ERROR_PROVIDER_NOT_CONFIGURED = "provider_not_configured"
ERROR_IMAGE_NOT_SUPPORTED = "image_not_supported"
ERROR_IMAGE_INVALID = "image_invalid"

_RETRYABLE_HTTP_STATUS_CODES: frozenset[int] = frozenset({408, 429, 500, 502, 503, 504})
_PUBLIC_ERROR_TYPES: frozenset[str] = frozenset(
    {
        ERROR_PROVIDER_ERROR,
        ERROR_PROVIDER_NOT_CONFIGURED,
        ERROR_IMAGE_NOT_SUPPORTED,
        ERROR_IMAGE_INVALID,
        "http_error",
        "timeout_error",
        "url_error",
        "stream_error",
        "stream_incomplete",
        "incomplete_response",
        "unexpected_error",
    }
)
_PUBLIC_ERROR_CATEGORIES: frozenset[str] = frozenset(
    {
        "authentication",
        "insufficient_balance",
        "invalid_request",
        "network_error",
        "not_found",
        "payload_too_large",
        "rate_limited",
        "timeout",
        "upstream_http_error",
        "upstream_server_error",
    }
)
_PUBLIC_UPSTREAM_ERROR_CODES: frozenset[str] = frozenset(
    {
        "MissingSessionID",
        "authentication_error",
        "context_length_exceeded",
        "insufficient_quota",
        "invalid_api_key",
        "invalid_request_error",
        "model_not_found",
        "overloaded_error",
        "permission_error",
        "rate_limit_exceeded",
        "server_error",
    }
)
_PUBLIC_UPSTREAM_ERROR_CODE_MAP: dict[str, str] = {
    code.lower(): code for code in _PUBLIC_UPSTREAM_ERROR_CODES
}

# Checked before capability markers so upstream image fetch/decode errors
# (e.g. "Invalid image_url: image download timed out") are not misclassified
# as a text-only model.
_IMAGE_INVALID_MARKERS: tuple[str, ...] = (
    "download",
    "timed out",
    "timeout",
    "failed to fetch",
    "unable to fetch",
    "could not fetch",
    "could not retrieve",
    "invalid image",
    "corrupt",
    "cannot decode",
    "decoding image",
    "unsupported image format",
    "unsupported image type",
    "image size",
    "image too large",
    "bad image",
)

_IMAGE_UNSUPPORTED_MARKERS: tuple[str, ...] = (
    "unknown variant `image_url`",
    "unknown variant 'image_url'",
    'unknown variant "image_url"',
    "unknown variant `input_image`",
    "unknown variant 'input_image'",
    'unknown variant "input_image"',
    "invalid type: sequence, expected a string",
    "does not support image",
    "does not support vision",
    "does not support multimodal",
    "not support image",
    "not support vision",
    "not support multimodal",
    "image_url is not supported",
    "input_image is not supported",
    "image input is not supported",
    "vision is not supported",
    "multimodal is not supported",
    "unsupported image_url",
    "unsupported input_image",
    "not a multimodal model",
    "text-only model",
)


def _count_message_images(messages: list[dict[str, Any]]) -> int:
    total = 0
    for item in messages:
        if not isinstance(item, dict):
            continue
        chat = item.get("chat_message")
        content = chat.get("content") if isinstance(chat, dict) else item.get("content")
        if not isinstance(content, list):
            continue
        for part in content:
            if not isinstance(part, dict):
                continue
            if str(part.get("type") or "") in {"image_url", "input_image"}:
                total += 1
    return total


def _http_error_category(status_code: int) -> str:
    if status_code in {400, 422}:
        return "invalid_request"
    if status_code in {401, 403}:
        return "authentication"
    if status_code == 402:
        return "insufficient_balance"
    if status_code == 404:
        return "not_found"
    if status_code in {408, 504}:
        return "timeout"
    if status_code == 413:
        return "payload_too_large"
    if status_code == 429:
        return "rate_limited"
    if 500 <= status_code < 600:
        return "upstream_server_error"
    return "upstream_http_error"


def _extract_raw_upstream_error_code(body_text: str | None) -> str | None:
    """Extract raw upstream error code/type candidate for allowlist matching and redacted logs only."""
    decoded = _safe_json_loads(body_text)
    if not isinstance(decoded, dict):
        return None
    candidates: list[Any] = []
    err = decoded.get("error")
    if isinstance(err, dict):
        candidates.append(err.get("code"))
        candidates.append(err.get("type"))
    candidates.append(decoded.get("code"))
    for raw in candidates:
        if isinstance(raw, str):
            cleaned = raw.strip()
            if cleaned:
                return cleaned
    return None


def _extract_public_upstream_error_code(raw_code: str | None) -> str | None:
    """Return canonical allowlisted upstream error code, or None for unknown values."""
    if not isinstance(raw_code, str) or not raw_code:
        return None
    return _PUBLIC_UPSTREAM_ERROR_CODE_MAP.get(raw_code.lower())


def _classify_http_error(
    *,
    status_code: int,
    body_text: str | None,
    has_images: bool,
) -> dict[str, Any]:
    if has_images and status_code in {400, 422}:
        lowered = (body_text or "").lower()
        if any(marker in lowered for marker in _IMAGE_INVALID_MARKERS):
            return {
                "type": ERROR_IMAGE_INVALID,
                "status_code": status_code,
                "category": "invalid_request",
                "retryable": False,
                "message": "图片链接无法访问或图片格式不被上游模型接受，请检查链接或更换图片后重试。",
            }
        if any(marker in lowered for marker in _IMAGE_UNSUPPORTED_MARKERS):
            return {
                "type": ERROR_IMAGE_NOT_SUPPORTED,
                "status_code": status_code,
                "category": "invalid_request",
                "retryable": False,
                "message": "当前配置的模型不支持图片输入，请切换至支持视觉理解的模型后重试。",
            }
    result: dict[str, Any] = {
        "type": "http_error",
        "status_code": status_code,
        "category": _http_error_category(status_code),
        "retryable": status_code in _RETRYABLE_HTTP_STATUS_CODES,
        "message": f"http_error status={status_code}",
    }
    # Only emit strictly allowlisted canonical codes so arbitrary upstream
    # identifiers can never propagate through ModelResponse.error into SSE.
    public_code = _extract_public_upstream_error_code(_extract_raw_upstream_error_code(body_text))
    if public_code is not None:
        result["upstream_code"] = public_code
    return result


class ProviderNotConfiguredError(ValueError):
    """The provider profile is disabled or has no API key."""


@dataclass(frozen=True)
class ModelToolCall:
    """Normalized function call emitted by provider model."""

    call_id: str
    name: str
    arguments: dict[str, Any]
    raw_arguments: Any = None
    parse_error: str | None = None


@dataclass(frozen=True)
class ModelResponse:
    """Normalized model response with optional tool calls."""

    text: str | None = None
    tool_calls: list[ModelToolCall] = field(default_factory=list)
    reasoning_items: list[dict[str, Any]] = field(default_factory=list)
    response_id: str | None = None
    error: dict[str, Any] | None = None
    reported_model: str | None = None
    finish_reason: str | None = None
    status: str | None = None
    usage: dict[str, Any] = field(default_factory=dict)
    raw_usage: dict[str, Any] | None = None
    duration_ms: float | None = None
    provider_ttft_ms: float | None = None
    stream_mode: str = "synthetic"
    protocol: str | None = None
    transcript: dict[str, Any] = field(default_factory=dict)


async def collect_stream(
    events: AsyncIterator[StreamEvent],
    on_text: Callable[[str], None] | None = None,
) -> ModelResponse:
    """Drain a provider stream and return its StreamDone response.

    ``on_text`` receives each TextDelta. The stream is closed on exit, so
    cancelling the caller closes the upstream connection.
    """
    final: ModelResponse | None = None
    async with aclosing(events) as stream:
        async for event in stream:
            if isinstance(event, TextDelta) and on_text is not None:
                on_text(event.text)
            elif isinstance(event, StreamDone):
                final = event.response
    if final is None:
        return ModelResponse(error={"type": "provider_error", "message": "stream ended without a final response"},
                             status="failed")
    return final


@dataclass(frozen=True)
class ModelCapabilities:
    """Model limits discovered from an OpenAI-compatible ``GET /models`` endpoint."""

    model_id: str
    context_window: int | None = None
    max_output_tokens: int | None = None


_CONTEXT_WINDOW_KEYS: tuple[str, ...] = (
    "context_window",
    "context_length",
    "max_model_len",
    "max_context_length",
    "max_context_tokens",
    "input_token_limit",
)
_MAX_OUTPUT_KEYS: tuple[str, ...] = (
    "max_output_tokens",
    "max_completion_tokens",
    "output_token_limit",
)
_MODELS_RETRY_BACKOFF_SECONDS = 300.0
_MODELS_FETCH_TIMEOUT_SECONDS = 10.0
# Safety fallback only when the provider is enabled, LLM_CONTEXT_WINDOW_TOKENS
# is unset, and GET /models fails or omits context_window — prevents unbounded
# context growth while never clipping models that report their real limit.
DEFAULT_FALLBACK_CONTEXT_WINDOW_TOKENS = 131072


def _positive_int_from_mapping(payload: dict[str, Any], keys: tuple[str, ...]) -> int | None:
    for key in keys:
        value = payload.get(key)
        if isinstance(value, bool) or value is None:
            continue
        if isinstance(value, (int, float)):
            parsed = int(value)
            if parsed > 0:
                return parsed
        elif isinstance(value, str):
            try:
                parsed = int(value.strip())
            except ValueError:
                continue
            if parsed > 0:
                return parsed
    return None


def _extract_model_capabilities(item: Any) -> ModelCapabilities | None:
    if not isinstance(item, dict):
        return None
    raw_id = item.get("id")
    if not isinstance(raw_id, str) or not raw_id.strip():
        return None
    model_id = raw_id.strip()
    context_window = _positive_int_from_mapping(item, _CONTEXT_WINDOW_KEYS)
    max_output = _positive_int_from_mapping(item, _MAX_OUTPUT_KEYS)
    top_provider = item.get("top_provider")
    if isinstance(top_provider, dict):
        if context_window is None:
            context_window = _positive_int_from_mapping(top_provider, _CONTEXT_WINDOW_KEYS)
        if max_output is None:
            max_output = _positive_int_from_mapping(top_provider, _MAX_OUTPUT_KEYS)
    return ModelCapabilities(
        model_id=model_id,
        context_window=context_window,
        max_output_tokens=max_output,
    )


class ProviderAdapter:
    """Execute one model turn against OpenAI-compatible provider."""

    def __init__(
        self,
        config: LLMConfig,
        *,
        api_key_provider: Callable[[], str | None] | None = None,
        on_response: Callable[[ModelResponse], None] | None = None,
        policy: ProviderPolicy | None = None,
    ) -> None:
        self._config = config
        self._api_key_provider = api_key_provider
        self._on_response = on_response
        self._policy = policy
        self._model_capabilities: dict[str, ModelCapabilities] = {}
        self._models_loaded: bool = False
        self._models_retry_after: float = 0.0
        self._fallback_warned: bool = False
        self._models_fetch_locks: WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock] = WeakKeyDictionary()

    def _resolve_api_key(self) -> str:
        if self._api_key_provider is not None:
            raw = self._api_key_provider()
            return raw.strip() if isinstance(raw, str) else ""
        return self._config.api_key.strip()

    @property
    def enabled(self) -> bool:
        return self._config.profile_enabled and bool(self._resolve_api_key())

    @property
    def streaming(self) -> bool:
        return self._config.stream

    @property
    def context_window_tokens(self) -> int | None:
        """Configured context limit, or cached limit discovered from ``GET /models``."""
        if self._config.context_window_tokens is not None:
            return self._config.context_window_tokens
        cap = self._lookup_model_capabilities(self._config.model)
        return cap.context_window if cap is not None else None

    def _lookup_model_capabilities(self, model: str | None) -> ModelCapabilities | None:
        target = (model or self._config.model or "").strip()
        if not target:
            return None
        direct = self._model_capabilities.get(target)
        if direct is not None:
            return direct
        lowered = target.lower()
        for key, value in self._model_capabilities.items():
            if key.lower() == lowered:
                return value
        return None

    async def refresh_model_metadata(self, *, force: bool = False) -> dict[str, ModelCapabilities]:
        """Fetch model capabilities from ``GET {base_url}/models`` and cache them.

        Never raises on upstream/network failure so startup and chat turns stay
        resilient; failed fetches back off before retrying.
        """
        if not self.enabled:
            return {}
        now = monotonic()
        if not force and (self._models_loaded or now < self._models_retry_after):
            return dict(self._model_capabilities)
        loop = asyncio.get_running_loop()
        lock = self._models_fetch_locks.setdefault(loop, asyncio.Lock())
        async with lock:
            now = monotonic()
            if not force and (self._models_loaded or now < self._models_retry_after):
                return dict(self._model_capabilities)
            endpoint = self._config.base_url.rstrip("/") + "/models"
            timeout = min(self._config.timeout_seconds, _MODELS_FETCH_TIMEOUT_SECONDS)
            try:
                async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
                    response = await client.get(endpoint, headers=self._headers(include_policy=False))
                    response.raise_for_status()
                decoded = _safe_json_loads(response.text)
            except httpx.HTTPStatusError as exc:
                self._models_retry_after = monotonic() + _MODELS_RETRY_BACKOFF_SECONDS
                logger.warning(
                    "llm.models_fetch_failed model_ref=%s error_type=%s status_code=%s",
                    log_ref(self._config.model),
                    type(exc).__name__,
                    exc.response.status_code,
                )
                return dict(self._model_capabilities)
            except Exception as exc:
                self._models_retry_after = monotonic() + _MODELS_RETRY_BACKOFF_SECONDS
                logger.warning(
                    "llm.models_fetch_failed model_ref=%s error_type=%s",
                    log_ref(self._config.model),
                    type(exc).__name__,
                )
                return dict(self._model_capabilities)

            rows = decoded.get("data") if isinstance(decoded, dict) else None
            if not isinstance(rows, list):
                self._models_retry_after = monotonic() + _MODELS_RETRY_BACKOFF_SECONDS
                return dict(self._model_capabilities)

            discovered: dict[str, ModelCapabilities] = {}
            for item in rows:
                cap = _extract_model_capabilities(item)
                if cap is not None:
                    discovered[cap.model_id] = cap
            self._model_capabilities = discovered
            self._models_loaded = True
            self._models_retry_after = 0.0
            active = self._lookup_model_capabilities(self._config.model)
            logger.info(
                "llm.models_loaded model_ref=%s discovered_count=%s context_window=%s max_output_tokens=%s",
                log_ref(self._config.model),
                len(discovered),
                active.context_window if active is not None else None,
                active.max_output_tokens if active is not None else None,
            )
            return dict(discovered)

    async def resolve_context_window_tokens(self, *, model: str | None = None) -> int | None:
        """Resolve context window limit: explicit config, then dynamic ``GET /models``, then safe fallback."""
        if self._config.context_window_tokens is not None:
            return self._config.context_window_tokens
        if not self.enabled:
            return None
        cap = self._lookup_model_capabilities(model)
        if cap is None and not self._models_loaded:
            await self.refresh_model_metadata()
            cap = self._lookup_model_capabilities(model)
        if cap is not None and cap.context_window is not None:
            return cap.context_window
        if not self._fallback_warned:
            self._fallback_warned = True
            logger.warning(
                "llm.context_window_fallback model_ref=%s fallback_tokens=%s "
                "reason=models_endpoint_missing_context_window",
                log_ref((model or self._config.model or "").strip()),
                DEFAULT_FALLBACK_CONTEXT_WINDOW_TOKENS,
            )
        return DEFAULT_FALLBACK_CONTEXT_WINDOW_TOKENS

    async def complete(
        self,
        *,
        instructions: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        runtime_hints: dict[str, Any] | None = None,
        model: str | None = None,
        reasoning_effort: str | None = None,
        session_id: str | None = None,
    ) -> ModelResponse:
        # ``model`` is accepted for AgentNode overrides but not yet mapped.
        if self._config.stream:
            return await collect_stream(self._stream_events(
                instructions=instructions, messages=messages, tools=tools, runtime_hints=runtime_hints,
                reasoning_effort=reasoning_effort, session_id=session_id))
        started = perf_counter()
        protocol = "chat_completions"
        raw_upstream_codes: list[str] = []
        try:
            protocol = self._protocol()
            tool_choice = self._prepare_request(protocol=protocol, instructions=instructions, messages=messages,
                                                tools=tools, runtime_hints=runtime_hints, session_id=session_id)
            headers = self._headers(session_id=session_id)
            method = self._try_chat_completions if protocol == "chat_completions" else self._try_responses_api
            response, error = await method(
                instructions=instructions,
                messages=messages,
                tools=tools,
                tool_choice=tool_choice,
                reasoning_effort=reasoning_effort,
                headers=headers,
                on_raw_upstream_code=raw_upstream_codes.append,
            )
            response = response or self._error_response(error or "empty provider response")
        except ProviderNotConfiguredError as exc:
            response = self._error_response(str(exc), error_type=ERROR_PROVIDER_NOT_CONFIGURED)
        except (ValueError, TypeError) as exc:
            response = self._error_response(str(exc))
        raw_upstream_code = raw_upstream_codes[0] if raw_upstream_codes else None
        return self._finish_response(response, started, protocol, raw_upstream_code=raw_upstream_code)

    def _headers(
        self,
        accept: str = "application/json",
        *,
        session_id: str | None = None,
        include_policy: bool = True,
    ) -> dict[str, str]:
        key = self._resolve_api_key()
        headers = {
            self._config.auth_header: f"Bearer {key}" if self._config.auth_header.lower() == "authorization" else key,
            "Content-Type": "application/json",
            "Accept": accept,
        }
        if include_policy and self._policy is not None:
            headers.update(
                resolve_policy_headers(
                    self._policy,
                    session_id=session_id,
                    auth_header=self._config.auth_header,
                )
            )
        return headers

    async def stream(
        self,
        *,
        instructions: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        runtime_hints: dict[str, Any] | None = None,
        model: str | None = None,
        reasoning_effort: str | None = None,
        session_id: str | None = None,
    ) -> AsyncIterator[StreamEvent]:
        """Yield normalized deltas, then one StreamDone with the collected response.

        Closing this generator (or cancelling its consumer) closes the upstream connection.
        """
        async with aclosing(self._stream_events(instructions=instructions, messages=messages,
                                                tools=tools, runtime_hints=runtime_hints,
                                                reasoning_effort=reasoning_effort,
                                                session_id=session_id)) as events:
            async for event in events:
                yield event

    async def _stream_events(
        self,
        *,
        instructions: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        runtime_hints: dict[str, Any] | None = None,
        reasoning_effort: str | None = None,
        session_id: str | None = None,
    ) -> AsyncIterator[StreamEvent]:
        # complete() consumes this directly so subclasses wrapping stream() and
        # complete() (e.g. evaluation budget/recording) never count one call twice.
        started = perf_counter()
        protocol = "chat_completions"
        stream_error: dict[str, Any] | None = None
        ttft_ms: float | None = None
        try:
            protocol = self._protocol()
            tool_choice = self._prepare_request(protocol=protocol, instructions=instructions, messages=messages,
                                                tools=tools, runtime_hints=runtime_hints, session_id=session_id)
            headers = self._headers("text/event-stream", session_id=session_id)
            if protocol == "chat_completions":
                collector: ChatStreamCollector | ResponsesStreamCollector = ChatStreamCollector()
                endpoint, payload = self._build_chat_request(
                    instructions=instructions, messages=messages, tools=tools,
                    tool_choice=tool_choice, stream=True, reasoning_effort=reasoning_effort)
                parse = self._parse_chat_body
            else:
                collector = ResponsesStreamCollector()
                endpoint, payload = self._build_responses_request(
                    instructions=instructions, messages=messages, tools=tools,
                    tool_choice=tool_choice, stream=True, reasoning_effort=reasoning_effort)
                parse = self._parse_responses_body
        except ProviderNotConfiguredError as exc:
            yield StreamDone(
                self._finish_response(
                    self._error_response(str(exc), error_type=ERROR_PROVIDER_NOT_CONFIGURED),
                    started,
                    protocol,
                )
            )
            return
        except (ValueError, TypeError) as exc:
            yield StreamDone(self._finish_response(self._error_response(str(exc)), started, protocol))
            return

        skipped = 0
        has_images = _count_message_images(messages) > 0
        raw_upstream_code: str | None = None
        try:
            async with httpx.AsyncClient(
                timeout=self._config.timeout_seconds,
                follow_redirects=False,
            ) as client:
                async with client.stream("POST", endpoint, json=payload, headers=headers) as http_response:
                    if http_response.status_code >= 400:
                        raw_error = (await http_response.aread())[:2048].decode("utf-8", errors="replace")
                        raw_upstream_code = _extract_raw_upstream_error_code(raw_error)
                        stream_error = _classify_http_error(
                            status_code=http_response.status_code,
                            body_text=raw_error,
                            has_images=has_images,
                        )
                    else:
                        async for line in http_response.aiter_lines():
                            parsed = parse_sse_line(line)
                            if parsed is None:
                                continue
                            kind, body = parsed
                            if kind == "invalid":
                                skipped += 1
                                continue
                            if kind == "done":
                                collector.mark_done()
                                break
                            for event in collector.feed(body):
                                if ttft_ms is None:
                                    ttft_ms = (perf_counter() - started) * 1000
                                yield event
                            if collector.finished:
                                break
        except httpx.TimeoutException:
            stream_error = {
                "type": "timeout_error",
                "category": "timeout",
                "retryable": True,
                "message": "timeout_error stream timed out",
            }
        except httpx.RequestError as exc:
            stream_error = {
                "type": "url_error",
                "category": "network_error",
                "retryable": True,
                "message": f"url_error {type(exc).__name__}",
            }
        except Exception as exc:  # pragma: no cover
            stream_error = {"type": "unexpected_error", "message": f"unexpected_error {type(exc).__name__}"}
        if skipped:
            logger.warning("llm.stream.invalid_lines count=%s", skipped)
        stream_error = stream_error or collector.error
        if stream_error is None and not collector.complete:
            stream_error = {"type": "stream_incomplete", "message": "stream ended before completion"}

        response, parse_error = parse(collector.decoded(), tool_choice)
        if response is None or (stream_error is not None and not response.text and not response.tool_calls):
            response = ModelResponse(
                error=stream_error or {"type": "provider_error", "message": parse_error or "empty provider response"},
                status="failed")
        elif stream_error is not None:
            response = replace(response, status="incomplete", error=stream_error)
        response = replace(response, stream_mode="provider", provider_ttft_ms=ttft_ms)
        yield StreamDone(self._finish_response(response, started, protocol, raw_upstream_code=raw_upstream_code))

    def _protocol(self) -> str:
        return "chat_completions" if self._prefer_chat_completions() else "responses"

    def _prepare_request(
        self,
        *,
        protocol: str,
        instructions: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        runtime_hints: dict[str, Any] | None,
        session_id: str | None = None,
    ) -> str:
        """Check the provider is usable, resolve tool_choice and log the request; raises ValueError."""
        if not self.enabled:
            raise ProviderNotConfiguredError("模型服务未配置或已禁用。")
        tool_choice = self._resolve_tool_choice(tools=tools, runtime_hints=runtime_hints)
        self._log_request_summary(
            active_subagent=str((runtime_hints or {}).get("active_subagent") or "").strip(),
            tool_choice=tool_choice, instructions=instructions, messages=messages,
            tools=tools, protocol=protocol, session_id=session_id,
        )
        return tool_choice

    def _finish_response(
        self,
        response: ModelResponse,
        started: float,
        protocol: str,
        *,
        raw_upstream_code: str | None = None,
    ) -> ModelResponse:
        response = replace(response, duration_ms=(perf_counter() - started) * 1000, protocol=protocol)
        self._log_response_summary(
            provider=protocol,
            response=response,
            raw_upstream_code=raw_upstream_code,
        )
        if self._on_response is not None:
            try:
                self._on_response(response)
            except Exception as exc:
                logger.warning(
                    "llm.on_response_failed provider=%s exception_type=%s",
                    protocol,
                    type(exc).__name__,
                )
        return response

    async def _post_json(
        self,
        *,
        endpoint: str,
        payload: dict[str, Any],
        has_images: bool = False,
        headers: dict[str, str] | None = None,
        on_raw_upstream_code: Callable[[str], None] | None = None,
    ) -> tuple[dict[str, Any] | None, dict[str, Any] | str | None]:
        request_headers = headers if headers is not None else self._headers()
        try:
            async with httpx.AsyncClient(
                timeout=self._config.timeout_seconds,
                follow_redirects=False,
            ) as client:
                response = await client.post(
                    endpoint,
                    json=payload,
                    headers=request_headers,
                )
                response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            body_text = exc.response.text[:2048]
            raw_code = _extract_raw_upstream_error_code(body_text)
            if raw_code is not None and on_raw_upstream_code is not None:
                on_raw_upstream_code(raw_code)
            return None, _classify_http_error(
                status_code=exc.response.status_code,
                body_text=body_text,
                has_images=has_images,
            )
        except httpx.TimeoutException:
            return None, {
                "type": "timeout_error",
                "category": "timeout",
                "retryable": True,
                "message": "timeout_error request timed out",
            }
        except httpx.RequestError as exc:
            return None, {
                "type": "url_error",
                "category": "network_error",
                "retryable": True,
                "message": f"url_error {type(exc).__name__}",
            }
        except Exception as exc:  # pragma: no cover
            return None, {"type": "unexpected_error", "message": f"unexpected_error {type(exc).__name__}"}
        decoded = _safe_json_loads(response.text)
        if not isinstance(decoded, dict):
            return None, "response body is not a JSON object"
        return decoded, None

    def _build_responses_request(
        self,
        *,
        instructions: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        tool_choice: str,
        stream: bool = False,
        reasoning_effort: str | None = None,
    ) -> tuple[str, dict[str, Any]]:
        """构建http请求所需要的endpoint跟payload（response模式）"""
        endpoint = self._config.base_url.rstrip("/") + "/responses"
        payload: dict[str, Any] = {
            "model": self._config.model,
            "instructions": instructions,
            "input": self._normalize_responses_messages(messages),
            "store": False,
            "include": ["reasoning.encrypted_content"],
            "temperature": self._config.temperature,
            "max_output_tokens": self._config.max_tokens,
            "tool_choice": tool_choice,
            "parallel_tool_calls": self._config.parallel_tool_calls,
        }
        self._apply_parameters(payload, "responses")
        self._apply_reasoning_effort(payload, protocol="responses", reasoning_effort=reasoning_effort)
        if stream:
            payload["stream"] = True
        if tools:
            payload["tools"] = [self._to_responses_tool(tool) for tool in tools]
        return endpoint, payload

    async def _try_responses_api(
        self,
        *,
        instructions: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        tool_choice: str,
        reasoning_effort: str | None = None,
        headers: dict[str, str] | None = None,
        on_raw_upstream_code: Callable[[str], None] | None = None,
    ) -> tuple[ModelResponse | None, dict[str, Any] | str | None]:
        endpoint, payload = self._build_responses_request(
            instructions=instructions, messages=messages, tools=tools, tool_choice=tool_choice,
            reasoning_effort=reasoning_effort,
        )
        decoded, request_error = await self._post_json(
            endpoint=endpoint,
            payload=payload,
            has_images=_count_message_images(messages) > 0,
            headers=headers,
            on_raw_upstream_code=on_raw_upstream_code,
        )
        if not isinstance(decoded, dict):
            return None, request_error or "responses api returned no data"
        return self._parse_responses_body(decoded, tool_choice)

    def _parse_responses_body(
        self, decoded: dict[str, Any], tool_choice: str
    ) -> tuple[ModelResponse | None, str | None]:
        tool_calls: list[ModelToolCall] = []
        reasoning: list[dict[str, Any]] = []
        text_chunks: list[str] = []
        output = decoded.get("output")
        if isinstance(output, list):
            for item in output:
                if not isinstance(item, dict):
                    continue
                item_type = str(item.get("type") or "")
                if item_type == "function_call":
                    tool_call = self._parse_responses_tool_call(item)
                    if tool_call:
                        tool_calls.append(tool_call)
                    continue
                if item_type == "reasoning":
                    reasoning.append(item)
                    continue
                if item_type == "message":
                    text_chunks.extend(self._extract_responses_message_text(item))
                    continue
                if item_type == "output_text":
                    chunk = str(item.get("text") or "").strip()
                    if chunk:
                        text_chunks.append(chunk)

        if not text_chunks:
            output_text = decoded.get("output_text")
            if isinstance(output_text, str) and output_text.strip():
                text_chunks.append(output_text.strip())

        text = "\n".join(chunk for chunk in text_chunks if chunk).strip() or None
        if tool_choice == "required" and not tool_calls:
            return None, "responses api returned no tool_calls under required tool_choice"
        if text is None and not tool_calls:
            return None, "responses api returned no text, tool_calls, or reasoning"

        response_id = decoded.get("id")
        return (
            ModelResponse(
                text=text,
                tool_calls=tool_calls,
                reasoning_items=reasoning,
                response_id=str(response_id) if response_id is not None else None,
                reported_model=decoded.get("model"), status=decoded.get("status"),
                error=({"type": "incomplete_response", "message": str(decoded.get("incomplete_details") or decoded.get("error") or decoded.get("status"))}
                       if decoded.get("status") not in (None, "completed") or decoded.get("error") else None),
                usage=self._usage(decoded.get("usage")), raw_usage=decoded.get("usage"),
                transcript={"responses_output": deepcopy(output or [])},
            ),
            None,
        )

    def _to_responses_tool(self, tool: dict[str, Any]) -> dict[str, Any]:
        if tool.get("type") == "function" and isinstance(tool.get("function"), dict):
            function = tool["function"]
            payload = {
                "type": "function",
                "name": function.get("name"),
                "description": function.get("description"),
                "parameters": function.get("parameters"),
            }
            if "strict" in function:
                payload["strict"] = function.get("strict")
            return payload
        return tool

    def _parse_responses_tool_call(self, payload: dict[str, Any]) -> ModelToolCall | None:
        name = payload.get("name")
        if not isinstance(name, str) or not name:
            return None
        raw_args = payload.get("arguments")
        args, parse_error = self._parse_arguments(raw_args)
        call_id = payload.get("call_id") or payload.get("id") or f"call_{uuid4().hex[:12]}"
        return ModelToolCall(call_id=str(call_id), name=name, arguments=args, raw_arguments=raw_args, parse_error=parse_error)

    def _extract_responses_message_text(self, message_item: dict[str, Any]) -> list[str]:
        chunks: list[str] = []
        content = message_item.get("content")
        if isinstance(content, list):
            for part in content:
                if isinstance(part, dict) and str(part.get("type")) == "output_text":
                    text = str(part.get("text") or "").strip()
                    if text:
                        chunks.append(text)
        return chunks

    def _build_chat_request(
        self,
        *,
        instructions: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        tool_choice: str,
        stream: bool = False,
        reasoning_effort: str | None = None,
    ) -> tuple[str, dict[str, Any]]:
        """构建http请求所需要的endpoint跟payload（completion模式）"""
        endpoint = self._config.base_url.rstrip("/") + "/chat/completions"
        raw_tool_messages = sum(
            1
            for item in messages
            if isinstance(item, dict) and str(item.get("role") or "") == "tool"
        )
        normalized_messages = self._normalize_chat_messages(messages)
        if raw_tool_messages > 0:
            logger.debug(
                "llm.chat.normalize dropped_tool_messages=%s raw_messages=%s normalized_messages=%s",
                raw_tool_messages,
                len(messages),
                len(normalized_messages),
            )
        payload = self._build_chat_payload(
            instructions=instructions,
            messages=normalized_messages,
            tools=tools,
            tool_choice=tool_choice,
            stream=stream,
            reasoning_effort=reasoning_effort,
        )
        return endpoint, payload

    async def _try_chat_completions(
        self,
        *,
        instructions: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        tool_choice: str,
        reasoning_effort: str | None = None,
        headers: dict[str, str] | None = None,
        on_raw_upstream_code: Callable[[str], None] | None = None,
    ) -> tuple[ModelResponse | None, dict[str, Any] | str | None]:
        endpoint, payload = self._build_chat_request(
            instructions=instructions, messages=messages, tools=tools, tool_choice=tool_choice,
            reasoning_effort=reasoning_effort,
        )
        decoded, request_error = await self._post_json(
            endpoint=endpoint,
            payload=payload,
            has_images=_count_message_images(messages) > 0,
            headers=headers,
            on_raw_upstream_code=on_raw_upstream_code,
        )
        if not isinstance(decoded, dict):
            return None, request_error or "chat completions api returned no data"
        return self._parse_chat_body(decoded, tool_choice)

    def _parse_chat_body(
        self, decoded: dict[str, Any], tool_choice: str
    ) -> tuple[ModelResponse | None, str | None]:
        choices = decoded.get("choices")
        if not isinstance(choices, list) or not choices:
            return None, "chat completions api returned empty choices"

        first = choices[0] if isinstance(choices[0], dict) else {}
        message = first.get("message") if isinstance(first, dict) else None
        if not isinstance(message, dict):
            return None, "chat completions api returned invalid message payload"

        text = self._extract_chat_text(message.get("content"))
        reasoning = self._extract_chat_reasoning(message.get("reasoning_content"))
        tool_calls: list[ModelToolCall] = []
        raw_tool_calls = message.get("tool_calls")
        if isinstance(raw_tool_calls, list):
            for raw_call in raw_tool_calls:
                parsed = self._parse_chat_tool_call(raw_call)
                if parsed:
                    tool_calls.append(parsed)

        if tool_choice == "required" and not tool_calls:
            return None, "chat completions api returned no tool_calls under required tool_choice"
        finish = first.get("finish_reason")
        if text is None and not tool_calls and finish in (None, "stop", "tool_calls"):
            finish = "empty_response"
        return ModelResponse(text=text, tool_calls=tool_calls, reasoning_items=reasoning,
            response_id=decoded.get("id"), reported_model=decoded.get("model"), finish_reason=finish,
            status="completed" if finish in (None, "stop", "tool_calls") else "incomplete",
            error=({"type": "incomplete_response", "message": str(finish)} if finish not in (None, "stop", "tool_calls") else None),
            usage=self._usage(decoded.get("usage")), raw_usage=decoded.get("usage"),
            transcript={"chat_message": deepcopy(message)}), None

    def _build_chat_payload(
        self,
        *,
        instructions: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        tool_choice: str,
        stream: bool = False,
        reasoning_effort: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self._config.model,
            "messages": [{"role": "system", "content": instructions}] + messages,
            "temperature": self._config.temperature,
            "max_tokens": self._config.max_tokens,
            "stream": stream,
        }
        if stream:
            payload["stream_options"] = {"include_usage": True}
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = tool_choice
            if self._config.parallel_tool_calls:
                payload["parallel_tool_calls"] = True
        self._apply_parameters(payload, "chat_completions")
        self._apply_reasoning_effort(payload, protocol="chat_completions", reasoning_effort=reasoning_effort)
        return payload

    def _apply_reasoning_effort(
        self,
        payload: dict[str, Any],
        *,
        protocol: str,
        reasoning_effort: str | None,
    ) -> None:
        """Map the session's thinking mode onto the provider protocol.

        DeepSeek's Chat Completions API toggles thinking with a top-level
        ``thinking`` object and only accepts its own effort enum, so the
        portable ``medium`` value is translated to DeepSeek's ``high``.
        """
        if reasoning_effort is None:
            return
        effort = reasoning_effort.strip().lower()
        if not effort:
            return
        if protocol == "responses":
            payload["reasoning"] = {"effort": self._provider_effort(effort)}
            return
        if self._is_deepseek_compatible():
            payload["thinking"] = {"type": "disabled" if effort == "none" else "enabled"}
            if effort == "none":
                payload.pop("reasoning_effort", None)
            else:
                payload["reasoning_effort"] = self._provider_effort(effort)
            return
        payload["reasoning_effort"] = effort

    def _provider_effort(self, effort: str) -> str:
        if not self._is_deepseek_compatible():
            return effort
        return {
            "minimal": "low",
            "low": "low",
            "medium": "high",
            "high": "high",
            "max": "max",
            "xhigh": "high",
            "ultra": "max",
        }.get(effort, effort)

    def _apply_parameters(self, payload: dict[str, Any], protocol: str) -> None:
        if not self._config.send_temperature:
            payload.pop("temperature", None)
        if protocol == "chat_completions" and self._config.token_limit_parameter != "max_tokens":
            payload[self._config.token_limit_parameter] = payload.pop("max_tokens")
        reserved = {"model", "messages", "input", "tools", "tool_choice", "stream", "store", "include", "instructions", "previous_response_id"}
        if reserved.intersection(self._config.extra_parameters):
            raise ValueError("extra_parameters cannot override protocol or tool controls")
        payload.update(deepcopy(self._config.extra_parameters))

    @staticmethod
    def _to_chat_content(content: Any) -> Any:
        if not isinstance(content, list):
            return content
        normalized_parts: list[dict[str, Any]] = []
        for part in content:
            if not isinstance(part, dict):
                continue
            part_type = str(part.get("type") or "")
            if part_type in {"text", "input_text"}:
                text = part.get("text")
                if isinstance(text, str):
                    normalized_parts.append({"type": "text", "text": text})
            elif part_type in {"image_url", "input_image"}:
                raw_image = part.get("image_url")
                url = raw_image.get("url") if isinstance(raw_image, dict) else raw_image
                if isinstance(url, str) and url.strip():
                    normalized_parts.append({"type": "image_url", "image_url": {"url": url.strip()}})
        return normalized_parts

    @staticmethod
    def _to_responses_content(content: Any) -> Any:
        if not isinstance(content, list):
            return content
        normalized_parts: list[dict[str, Any]] = []
        for part in content:
            if not isinstance(part, dict):
                continue
            part_type = str(part.get("type") or "")
            if part_type in {"text", "input_text"}:
                text = part.get("text")
                if isinstance(text, str):
                    normalized_parts.append({"type": "input_text", "text": text})
            elif part_type in {"image_url", "input_image"}:
                raw_image = part.get("image_url")
                url = raw_image.get("url") if isinstance(raw_image, dict) else raw_image
                if isinstance(url, str) and url.strip():
                    normalized_parts.append({"type": "input_image", "image_url": url.strip()})
        return normalized_parts

    def _normalize_chat_messages(self, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        normalized = []
        pending = set()
        for item in messages:
            if item.get("role") == "tool":
                if item.get("tool_call_id") in pending:
                    normalized.append({k: item[k] for k in ("role", "content", "tool_call_id")})
                    pending.remove(item["tool_call_id"])
                else:
                    normalized.append({"role": "assistant", "content": "[Legacy tool observation] " + str(item.get("content", ""))})
                continue
            message = deepcopy(item.get("chat_message") or {k: v for k, v in item.items() if k in ("role", "content", "tool_calls", "reasoning_content")})
            if message.get("role") in ("user", "assistant", "system"):
                if isinstance(message.get("content"), list):
                    message["content"] = self._to_chat_content(message["content"])
                normalized.append(message)
                pending.update(call["id"] for call in message.get("tool_calls", []))
        return normalized

    def _normalize_responses_messages(self, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        result = []
        pending = set()
        for item in messages:
            if item.get("responses_output") is not None:
                output = deepcopy(item["responses_output"])
                result.extend(output)
                pending.update(x["call_id"] for x in output if x.get("type") == "function_call")
            elif item.get("role") == "tool":
                call_id = item.get("tool_call_id")
                if call_id in pending:
                    result.append({"type": "function_call_output", "call_id": call_id, "output": item["content"]})
                    pending.remove(call_id)
                else:
                    result.append({"role": "assistant", "content": "[Legacy tool observation] " + str(item.get("content", ""))})
            else:
                # Chat history can be reused across configured protocols without fabricated IDs.
                chat = item.get("chat_message") or item
                raw_content = chat.get("content")
                if raw_content:
                    result.append({"role": chat["role"], "content": self._to_responses_content(raw_content)})
                for call in chat.get("tool_calls", []):
                    result.append({"type": "function_call", "call_id": call["id"], **call["function"]})
                    pending.add(call["id"])
        return result

    @staticmethod
    def _parse_arguments(raw: Any) -> tuple[dict[str, Any], str | None]:
        try:
            value = json.loads(raw) if isinstance(raw, str) else raw
            if not isinstance(value, dict):
                raise ValueError("tool arguments must be a JSON object")
            return value, None
        except (ValueError, TypeError) as exc:
            return {}, str(exc)

    @staticmethod
    def _usage(raw: Any) -> dict[str, Any]:
        raw = raw if isinstance(raw, dict) else {}
        input_details = raw.get("input_tokens_details") or raw.get("prompt_tokens_details") or {}
        output_details = raw.get("output_tokens_details") or raw.get("completion_tokens_details") or {}
        return {"input_tokens": raw.get("input_tokens", raw.get("prompt_tokens")),
                "output_tokens": raw.get("output_tokens", raw.get("completion_tokens")),
                "total_tokens": raw.get("total_tokens"),
                "cached_input_tokens": input_details.get("cached_tokens", raw.get("prompt_cache_hit_tokens")),
                "reasoning_tokens": output_details.get("reasoning_tokens")}

    def _extract_chat_text(self, raw_content: Any) -> str | None:
        if isinstance(raw_content, str):
            text = raw_content.strip()
            return text or None
        if isinstance(raw_content, list):
            chunks: list[str] = []
            for item in raw_content:
                if not isinstance(item, dict):
                    continue
                item_type = str(item.get("type") or "")
                if item_type not in {"text", "output_text"}:
                    continue
                value = str(item.get("text") or item.get("value") or "").strip()
                if value:
                    chunks.append(value)
            merged = "\n".join(chunks).strip()
            return merged or None
        return None

    def _extract_chat_reasoning(self, raw_reasoning: Any) -> list[dict[str, Any]]:
        if isinstance(raw_reasoning, str):
            text = raw_reasoning.strip()
            return [{"type": "reasoning", "text": text}] if text else []
        if isinstance(raw_reasoning, list):
            chunks: list[str] = []
            for item in raw_reasoning:
                if not isinstance(item, dict):
                    continue
                token = str(item.get("token") or "").strip()
                if token:
                    chunks.append(token)
            merged = "".join(chunks).strip()
            return [{"type": "reasoning", "text": merged}] if merged else []
        return []

    def _parse_chat_tool_call(self, raw_call: Any) -> ModelToolCall | None:
        if not isinstance(raw_call, dict):
            return None
        call_id = raw_call.get("id") or f"call_{uuid4().hex[:12]}"
        function = raw_call.get("function")
        if not isinstance(function, dict):
            return None
        name = function.get("name")
        if not isinstance(name, str) or not name:
            return None
        args_raw = function.get("arguments")
        args, parse_error = self._parse_arguments(args_raw)
        return ModelToolCall(call_id=str(call_id), name=name, arguments=args, raw_arguments=args_raw, parse_error=parse_error)

    def _error_response(
        self,
        error: str | dict[str, Any],
        *,
        error_type: str = ERROR_PROVIDER_ERROR,
    ) -> ModelResponse:
        if isinstance(error, dict):
            payload = dict(error)
            payload.setdefault("type", error_type)
            return ModelResponse(error=payload, status="failed")
        return ModelResponse(error={"type": error_type, "message": error}, status="failed")

    def _is_deepseek_compatible(self) -> bool:
        base = self._config.base_url.strip().lower()
        model = self._config.model.strip().lower()
        return "deepseek" in base or model.startswith("deepseek")

    def _prefer_chat_completions(self) -> bool:
        if self._config.api_mode not in ("auto", "responses", "chat_completions"):
            raise ValueError("unsupported api_mode")
        if self._config.api_mode != "auto":
            return self._config.api_mode == "chat_completions"
        if self._config.prefer_chat_completions:
            return True
        return self._is_deepseek_compatible()

    def _resolve_tool_choice(
        self,
        *,
        tools: list[dict[str, Any]],
        runtime_hints: dict[str, Any] | None,
    ) -> str:
        if not tools:
            return "none"
        _ = runtime_hints
        choice = self._config.tool_choice.strip().lower()
        if choice not in self._config.supported_tool_choices:
            raise ValueError(f"unsupported tool_choice: {choice}")
        return choice

    def _log_request_summary(
        self,
        *,
        active_subagent: str,
        tool_choice: str,
        instructions: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        protocol: str,
        session_id: str | None = None,
    ) -> None:
        logger.info(
            "llm.request provider_pref=%s model_ref=%s session_ref=%s subagent_ref=%s tool_choice_ref=%s tool_count=%s message_count=%s image_count=%s instruction_chars=%s",
            protocol,
            log_ref(self._config.model),
            log_ref(session_id),
            log_ref(active_subagent),
            log_ref(tool_choice),
            len(tools),
            len(messages),
            _count_message_images(messages),
            len(instructions),
        )

    def _log_response_summary(
        self,
        *,
        provider: str,
        response: ModelResponse,
        raw_upstream_code: str | None = None,
    ) -> None:
        input_tokens = response.usage.get("input_tokens") if isinstance(response.usage.get("input_tokens"), int) else None
        cached_tokens = (
            response.usage.get("cached_input_tokens")
            if isinstance(response.usage.get("cached_input_tokens"), int)
            else None
        )
        cache_hit_rate = (
            round(cached_tokens / input_tokens, 4)
            if input_tokens and cached_tokens is not None
            else None
        )
        logger.info(
            "llm.response provider=%s response_ref=%s completed=%s tool_calls=%s has_text=%s reasoning_items=%s input_tokens=%s cached_input_tokens=%s cache_hit_rate=%s total_tokens=%s has_error=%s text_chars=%s",
            provider,
            log_ref(response.response_id),
            response.status == "completed",
            len(response.tool_calls),
            bool(response.text),
            len(response.reasoning_items),
            input_tokens,
            cached_tokens,
            cache_hit_rate,
            response.usage.get("total_tokens") if isinstance(response.usage.get("total_tokens"), int) else None,
            response.error is not None,
            len(response.text or ""),
        )
        if response.error is not None:
            err = response.error
            raw_type = err.get("type") if isinstance(err.get("type"), str) else ""
            raw_category = err.get("category") if isinstance(err.get("category"), str) else ""
            code_for_log = (
                raw_upstream_code
                if isinstance(raw_upstream_code, str) and raw_upstream_code
                else (err.get("upstream_code") if isinstance(err.get("upstream_code"), str) else "")
            )
            raw_status = err.get("status_code")
            status_code = raw_status if isinstance(raw_status, int) and not isinstance(raw_status, bool) else "-"
            raw_retryable = err.get("retryable")
            retryable = raw_retryable if isinstance(raw_retryable, bool) else "-"
            logger.warning(
                "llm.error provider=%s model_ref=%s error_type=%s status_code=%s category=%s upstream_code=%s retryable=%s",
                provider,
                log_ref(self._config.model),
                log_public_label(raw_type, _PUBLIC_ERROR_TYPES) if raw_type else "-",
                status_code,
                log_public_label(raw_category, _PUBLIC_ERROR_CATEGORIES) if raw_category else "-",
                log_public_label(code_for_log, _PUBLIC_UPSTREAM_ERROR_CODES) if code_for_log else "-",
                retryable,
            )
