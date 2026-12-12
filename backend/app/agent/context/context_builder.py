"""Context assembly for ReAct runtime turns."""

from __future__ import annotations

import json
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from app.agent.context.prompt_loader import PromptLoader
from app.agent.context.context_payload import (
    ContextBlockKey,
    ContextBlockRefDto,
    ContextDirectoryDto,
    QueryContextDto,
    RouteContextDto,
    RuntimeContextPayloadDto,
    SearchCatalogContextDto,
    SearchCatalogShopDto,
    ShopArcadeContextDto,
    ShopBasicContextDto,
    ShopCommentContextDto,
    ShopDetailContextDto,
    ShopHoursContextDto,
    ShopPricingContextDto,
    ShopTransportContextDto,
)
from app.agent.runtime.session_state import AgentSessionState, AgentTurn, get_working_memory_artifact
from app.agent.subagents.roster import AgentDefinition
from app.agent.skills.registry import SkillRegistry
from app.protocol.messages import ChatRequest


@dataclass(frozen=True)
class BuiltContext:
    """Prepared prompt payload for provider adapter."""

    instructions: str
    messages: list[dict[str, Any]]


# Tool results are pruned for model input only; stored turns and artifacts keep
# the full output. Like a context compiler's tool-result pruner, oversized text
# keeps its head and tail (the closing rows and braces) and marks the elided
# middle, counted in Unicode code points.
_TOOL_MESSAGE_CHAR_BUDGET = 8192
_TOOL_MESSAGE_HEAD_CHARS = 4096
_TOOL_MESSAGE_TAIL_CHARS = 1024


def _prune_text(text: str) -> str:
    """``text`` when within budget; otherwise head + omission marker + tail."""
    if len(text) <= _TOOL_MESSAGE_CHAR_BUDGET:
        return text
    head = text[:_TOOL_MESSAGE_HEAD_CHARS]
    tail = text[-_TOOL_MESSAGE_TAIL_CHARS:]
    omitted = len(text) - _TOOL_MESSAGE_HEAD_CHARS - _TOOL_MESSAGE_TAIL_CHARS
    return f"{head}\n…[omitted {omitted} chars, full result stored in the session]…\n{tail}"


def _bounded_text(text: str) -> str:
    return _prune_text(text)


def _bounded_value(value: Any, budget: int | None = None) -> Any:
    """``value`` itself when its JSON fits; otherwise a pruned preview and its size."""
    if value is None:
        return None
    encoded = json.dumps(value, ensure_ascii=False, default=str)
    if len(encoded) <= (budget or _TOOL_MESSAGE_CHAR_BUDGET):
        return value
    return {"truncated": True, "chars": len(encoded), "preview": _prune_text(encoded)}


class ContextBuilder:
    """Build model instructions and messages from session history."""

    def __init__(
        self,
        *,
        prompt_loader: PromptLoader,
        history_turn_limit: int,
        skill_registry: SkillRegistry | None = None,
    ) -> None:
        self._prompt_loader = prompt_loader
        self._skill_registry = skill_registry
        self._history_turn_limit = max(4, history_turn_limit)

    def build(
        self,
        *,
        session_state: AgentSessionState,
        request: ChatRequest,
        subagent: AgentDefinition,
    ) -> BuiltContext:
        base_prompt = self._prompt_loader.base_prompt().strip()
        subagent_prompt = self._prompt_loader.agent_prompt(subagent).strip()
        skill_block = self._build_skill_block(session_state)
        client_location = self._client_location_payload(session_state=session_state, request=request)
        client_location_block = self._build_client_location_block(client_location)
        context_payload = self._build_context_payload(
            session_state=session_state,
            request=request,
            subagent=subagent,
        )
        turn_scope = "conversation" if subagent.role == "entry" else "worker"
        # Each agent sees only its own scope's tool results. A worker's inner
        # calls reach the entry agent through the worker envelope (its
        # ``invoke_worker`` result) and the promoted artifacts, never twice.
        history_turns = self._tail_turns(session_state.turns, scope=turn_scope)
        # A tool result that is already a native tool message in this request
        # must not be repeated in ``recent_tool_results``; the block only
        # carries results that fell out of the message window.
        in_messages = {
            turn.call_id for turn in history_turns if turn.role == "tool" and turn.call_id
        }
        recent_tool_turns = [
            turn
            for turn in session_state.turns
            if turn.scope == turn_scope and not (turn.call_id and turn.call_id in in_messages)
        ]
        runtime_hint = {
            "session_id": session_state.session_id,
            "turn_index": session_state.turn_index,
            "active_subagent": session_state.active_subagent,
            "intent": session_state.intent,
            "request": request.model_dump(mode="json"),
            "client_location": self._compact_value(client_location),
            "memory_summary": {
                "has_shops": bool(self._memory_value(session_state.working_memory, "shops")),
                "has_route": bool(self._memory_value(session_state.working_memory, "route")),
                "resolved_locations": self._compact_value(
                    self._memory_value(session_state.working_memory, "resolved_locations")
                ),
                "last_mcp_result": _bounded_value(
                    self._compact_value(session_state.working_memory.get("last_mcp_result")),
                ),
                "last_error": self._compact_value(
                    session_state.working_memory.get("last_error")
                ),
            },
            "worker_runs": self._build_worker_run_summaries(session_state.working_memory),
            "context_payload": self._compact_value(
                context_payload.model_dump(mode="json", exclude_none=True)
            ),
            "recent_tool_results": self._build_recent_tool_results(recent_tool_turns),
        }

        instruction_parts = [base_prompt]
        if skill_block:
            instruction_parts.append(skill_block)
        instruction_parts.extend(
            (
                subagent_prompt,
                client_location_block,
                "Runtime state (JSON):",
                json.dumps(runtime_hint, ensure_ascii=False),
            )
        )
        """
        instruction的标准报文结构如下：
        [系统基础指令]
        [技能参考文档块（如果有）]
        [子Agent指令]
        Runtime state (JSON):
        {
            "session_id": "...",
            "turn_index": 3,
            "active_subagent": "shop_recommender",
            "intent": "find_shop",
            "request": {
            ...
            },
            "memory_summary": {
                "has_shops": true,
                "has_route": false,
                "last_mcp_result": {
                ...
                },
                "last_error": null
            },
            "context_payload": {
                "directory": {
                    "active_intent": "find_shop",
                    "active_subagent": "shop_recommender",
                    "available_blocks": [
                        {
                            "block": "route",
                            "purpose": "Primary navigation facts for the final answer.",
                            "primary_fields": ["destination_name", "mode", "distance_m", "duration_s", "hint"]
                        },
                        {
                            "block": "search_catalog",
                            "purpose": "Top-level matched shop count and ranking preview.",
                            "primary_fields": ["total", "top_shops"]
                        },
                        ...
                    ],
                    "reading_order": ["route", "search_catalog", "query", "shop_details"],
                    "focus": "Use route as the main answer. Add destination detail only when it improves the reply.",
                    "top_shop_ids": [123, 456, 789]
                },
                "query": {
                    "keyword": "街机店",
                    "province_code": "31",
                    ...
                },
                "search_catalog": {
                    "total": 12,
                    "top_shops": [
                        {
                            ... shop summary fields ...,
                            "detail_sections": ["basic", "transport"]
                        },
                        ...
                    ]
                },
                "shop_details": [
                    {
                        "id": 123,
                        "basic": {
                            "name": "上海街机店A",
                            ...
                        },
                        "transport": {
                            "summary": "地铁2号线XX站步行500米"
                        },
                        "arcades": [
                            {
                                "title_name": "街霸5",
                                "quantity": 2,
                                "version": "2024夏季更新",
                                "comment": "新版本，支持联机对战"
                            },
                            ...
                        ],
                        "comment": {
                            "summary": "店内环境不错，适合聚会。"
                        }
                    },
                    ...
                ],
                "route": {
                    "destination_id": 123,
                    "destination_name": "上海街机店A",
                    "provider": "amap",
                    "mode": "driving",
                    "distance_m": 8500,
                    "duration_s": 1800,
                    "hint": "建议避开早晚高峰，途经XX路和YY路，可能有拥堵。"
                }
            },
            "recent_tool_results": [
                {
                    "tool": "amap_route",
                    "call_id": "abc123",
                    "status": "success",
                    "result": {
                        ... raw tool result, pruned and compacted for readability ...
                    }  
                },
                ...
            ]}
        """
        instructions = "\n\n".join(part for part in instruction_parts if part)
        """
        messages的结构是当前对话历史中最近的若干轮（由history_turn_limit控制），每轮包含：
        {
            "role": "user" | "assistant" | "tool",
            "content": "...",
            "name": "...",  # 可选，仅tool角色可能包含，表示工具名称
            "tool_call_id": "...",  # 可选，仅tool角色可能包含，表示工具调用ID
            "payload": {...}  # 可选，原始工具调用结果等额外信息
        }
        其中，tool角色的消息会额外包含工具调用的结果摘要（如果有），
        以便模型参考最近的工具输出进行决策。用户和助手消息则直接反映对话内容。
        """
        messages = [
            self._to_model_message(turn)
            for turn in self._tail_turns(session_state.turns, scope=turn_scope)
        ]
        return BuiltContext(instructions=instructions, messages=messages)

    def _client_location_payload(
        self,
        *,
        session_state: AgentSessionState,
        request: ChatRequest,
    ) -> dict[str, Any] | None:
        if request.location is not None:
            payload = request.location.model_dump(mode="json", exclude_none=True)
            compact = self._compact_value(payload)
            return compact if isinstance(compact, dict) and compact else None
        memory_location = self._memory_value(session_state.working_memory, "client_location")
        if isinstance(memory_location, dict):
            compact = self._compact_value(memory_location)
            return compact if isinstance(compact, dict) and compact else None
        return None

    def _build_client_location_block(self, payload: dict[str, Any] | None) -> str:
        if not payload:
            return ""

        lines = [
            "Client location context:",
            "Use this as the user's likely real-world location inferred from browser geolocation unless the user explicitly says otherwise.",
        ]
        lng = payload.get("lng")
        lat = payload.get("lat")
        if isinstance(lng, (int, float)) and isinstance(lat, (int, float)):
            lines.append(f"- Coordinates (WGS84): lng={lng:.6f}, lat={lat:.6f}")
        accuracy_m = payload.get("accuracy_m")
        if isinstance(accuracy_m, (int, float)):
            lines.append(f"- Accuracy radius: about {accuracy_m:.0f} meters")
        region_text = self._string_or_none(payload.get("region_text"))
        if region_text is None:
            region_text = self._join_location_parts(
                payload.get("province"),
                payload.get("city"),
                payload.get("district"),
                payload.get("township"),
            )
        if region_text:
            lines.append(f"- Region: {region_text}")
        formatted_address = self._string_or_none(payload.get("formatted_address"))
        if formatted_address:
            lines.append(f"- Formatted address: {formatted_address}")
        lines.append(
            "- This may reveal nearby intent, district-level preferences, or the implied route origin."
        )
        return "\n".join(lines)

    def _tail_turns(self, turns: list[AgentTurn], *, scope: str) -> list[AgentTurn]:
        scoped_turns: list[AgentTurn] = []
        for index, turn in enumerate(turns):
            if turn.scope != scope or not self._is_context_evidence(turn):
                continue
            following = turns[index + 1] if index + 1 < len(turns) else None
            if self._is_legacy_final_evidence(turn, following):
                continue
            scoped_turns.append(turn)
        if len(scoped_turns) <= self._history_turn_limit:
            return scoped_turns
        start = len(scoped_turns) - self._history_turn_limit
        # Retain the entire user turn so a tool-call/result group is never split.
        while start > 0 and scoped_turns[start].role != "user":
            start -= 1
        return scoped_turns[start:]

    @staticmethod
    def _is_context_evidence(turn: AgentTurn) -> bool:
        """Decide whether a stored turn belongs in the model message history.

        Failed model calls carry no usable assistant message. A model call whose
        text became the run's final reply is also represented by the dedicated
        final assistant turn; replaying its evidence would duplicate the same
        text in the next request.
        """
        model = turn.payload.get("model") if isinstance(turn.payload, dict) else None
        if not isinstance(model, dict):
            return True
        return not model.get("error") and not model.get("final_reply")

    @staticmethod
    def _is_legacy_final_evidence(turn: AgentTurn, following: AgentTurn | None) -> bool:
        """Drop a final-reply duplicate persisted before the ``final_reply`` marker.

        Older sessions store the same text in a model-evidence turn and in the
        immediately following final assistant turn. Only that exact pair is
        skipped; evidence with tool calls stays for protocol pairing.
        """
        if turn.role != "assistant" or turn.scope != "conversation" or following is None:
            return False
        model = turn.payload.get("model") if isinstance(turn.payload, dict) else None
        if not isinstance(model, dict) or model.get("error") or model.get("tool_calls"):
            return False
        if not turn.content.strip():
            return False
        return (
            following.role == "assistant"
            and following.scope == turn.scope
            and isinstance(following.payload, dict)
            and following.payload.get("final") is True
            and following.content.strip() == turn.content.strip()
        )

    def _to_model_message(self, turn: AgentTurn) -> dict[str, Any]:
        if turn.role == "tool":
            payload: dict[str, Any] = {
                "role": "tool",
                "content": _bounded_text(turn.content),
            }
            if turn.name:
                payload["name"] = turn.name
            if turn.call_id:
                payload["tool_call_id"] = turn.call_id
            return payload
        message: dict[str, Any] = {"role": turn.role, "content": turn.content}
        if turn.role == "assistant" and isinstance(turn.payload, dict):
            model_meta = turn.payload.get("model")
            transcript = model_meta.get("transcript") if isinstance(model_meta, dict) else None
            if isinstance(transcript, dict):
                chat_message = transcript.get("chat_message")
                if isinstance(chat_message, dict):
                    message["chat_message"] = deepcopy(chat_message)
                responses_output = transcript.get("responses_output")
                if isinstance(responses_output, list):
                    message["responses_output"] = deepcopy(responses_output)
        return message

    def _build_skill_block(self, state: AgentSessionState) -> str:
        resources = state.skill_execution.resources.values()
        if not resources:
            return ""
        # Structured wrapping keeps resource identity explicit without exposing host paths.
        return "Loaded skill resources (relative paths are based at each named skill):\n" + json.dumps(
            [{"name": item.name, "path": item.path, "content": item.content} for item in resources],
            ensure_ascii=False,
        )

    def _build_context_payload(
        self,
        *,
        session_state: AgentSessionState,
        request: ChatRequest,
        subagent: AgentDefinition,
    ) -> RuntimeContextPayloadDto:
        query = self._build_query_context(session_state=session_state, request=request)
        search_catalog = self._build_search_catalog(session_state=session_state)
        shop_details = self._build_shop_details(session_state=session_state)
        route = self._build_route_context(session_state=session_state)
        directory = self._build_directory(
            session_state=session_state,
            subagent=subagent,
            query=query,
            search_catalog=search_catalog,
            shop_details=shop_details,
            route=route,
        )
        return RuntimeContextPayloadDto(
            directory=directory,
            query=query,
            search_catalog=search_catalog,
            shop_details=shop_details,
            route=route,
        )

    def _build_directory(
        self,
        *,
        session_state: AgentSessionState,
        subagent: AgentDefinition,
        query: QueryContextDto | None,
        search_catalog: SearchCatalogContextDto | None,
        shop_details: list[ShopDetailContextDto],
        route: RouteContextDto | None,
    ) -> ContextDirectoryDto:
        available_blocks: list[ContextBlockRefDto] = []
        reading_order: list[ContextBlockKey] = []

        if route is not None:
            available_blocks.append(
                ContextBlockRefDto(
                    block="route",
                    purpose="Primary navigation facts for the final answer.",
                    primary_fields=["destination_name", "mode", "distance_m", "duration_s", "hint"],
                )
            )
            reading_order.append("route")
        if search_catalog is not None:
            available_blocks.append(
                ContextBlockRefDto(
                    block="search_catalog",
                    purpose="Top-level matched shop count and ranking preview.",
                    primary_fields=["total", "top_shops"],
                )
            )
            reading_order.append("search_catalog")
        if query is not None:
            available_blocks.append(
                ContextBlockRefDto(
                    block="query",
                    purpose="Structured filters and sort conditions behind the current result.",
                    primary_fields=["keyword", "region", "sort_by", "sort_order", "sort_title_name", "origin"],
                )
            )
            reading_order.append("query")
        if shop_details:
            available_blocks.append(
                ContextBlockRefDto(
                    block="shop_details",
                    purpose="Per-shop detail sections such as transport, arcades, and comments.",
                    primary_fields=["basic", "transport", "arcades", "comment"],
                )
            )
            reading_order.append("shop_details")

        # Keep detail blocks after primary catalog/route blocks unless route is the only answer anchor.
        if route is not None and "shop_details" in reading_order:
            reading_order = ["route", "search_catalog", "query", "shop_details"]
            reading_order = [item for item in reading_order if item in {block.block for block in available_blocks}]
        elif search_catalog is not None and "shop_details" in reading_order:
            reading_order = ["search_catalog", "query", "shop_details"]
            reading_order = [item for item in reading_order if item in {block.block for block in available_blocks}]

        return ContextDirectoryDto(
            skills=self._skill_registry.list_skills(agent_name=subagent.name) if self._skill_registry else [],
            active_intent=session_state.intent,
            active_subagent=subagent.name,
            available_blocks=available_blocks,
            reading_order=reading_order,
            focus=self._build_focus_text(search_catalog=search_catalog, route=route),
            top_shop_ids=[
                int(item.id)
                for item in (search_catalog.top_shops if search_catalog is not None else [])
                if item.id is not None
            ],
        )

    def _build_focus_text(
        self,
        *,
        search_catalog: SearchCatalogContextDto | None,
        route: RouteContextDto | None,
    ) -> str:
        if route is not None:
            return "Use route as the main answer. Add destination detail only when it improves the reply."
        total = search_catalog.total if search_catalog is not None else None
        if isinstance(total, int) and total <= 0:
            return "State that no shop matched the current filters, then suggest another keyword or region."
        if isinstance(total, int) and total > 0:
            return "Answer with matched count first, then mention top shops. Use detail sections only when relevant."
        return "Ask for the minimum missing input and avoid guessing unavailable facts."

    def _build_recent_tool_results(self, turns: list[AgentTurn]) -> list[dict[str, Any]]:
        tool_turns = [turn for turn in turns if turn.role == "tool"]
        if not tool_turns:
            return []

        recent = tool_turns[-6:]
        results: list[dict[str, Any]] = []
        for turn in recent:
            item: dict[str, Any] = {}
            if isinstance(turn.agent, str) and turn.agent:
                item["agent"] = turn.agent
            if isinstance(turn.name, str) and turn.name:
                item["tool"] = turn.name
            if isinstance(turn.call_id, str) and turn.call_id:
                item["call_id"] = turn.call_id
            if isinstance(turn.worker_run_id, str) and turn.worker_run_id:
                item["worker_run_id"] = turn.worker_run_id
            status = turn.payload.get("status") if isinstance(turn.payload, dict) else None
            if isinstance(status, str) and status:
                item["status"] = status
            arguments = self._tool_turn_arguments(turn)
            compact_arguments = self._compact_value(self._prune_tool_result(arguments))
            if compact_arguments not in (None, "", [], {}):
                item["arguments"] = _bounded_value(compact_arguments)
            result_payload = self._tool_turn_result(turn)
            compact_result = self._compact_value(self._prune_tool_result(result_payload))
            if compact_result not in (None, "", [], {}):
                item["result"] = _bounded_value(compact_result)
            if item:
                results.append(item)
        return results

    def _build_worker_run_summaries(self, memory: dict[str, Any]) -> list[dict[str, Any]]:
        worker_runs = memory.get("worker_runs")
        if not isinstance(worker_runs, list):
            return []
        summaries: list[dict[str, Any]] = []
        for item in worker_runs[-4:]:
            if not isinstance(item, dict):
                continue
            summary: dict[str, Any] = {}
            for key in ("worker", "run_id", "status", "summary", "missing_fields", "error", "task_preview"):
                value = item.get(key)
                compact = self._compact_value(value)
                if compact not in (None, "", [], {}):
                    summary[key] = compact
            if summary:
                summaries.append(summary)
        return summaries

    @staticmethod
    def _tool_turn_arguments(turn: AgentTurn) -> Any:
        """What the model asked for: the parsed call, not host-hydrated rows."""
        payload = turn.payload if isinstance(turn.payload, dict) else {}
        evidence = payload.get("argument_evidence")
        if isinstance(evidence, dict) and isinstance(evidence.get("parsed_arguments"), dict):
            return evidence["parsed_arguments"]
        return payload.get("arguments")

    def _tool_turn_result(self, turn: AgentTurn) -> Any:
        # Sessions saved before tool outputs were stored once keep a copy here.
        payload_result = turn.payload.get("result") if isinstance(turn.payload, dict) else None
        if isinstance(payload_result, dict):
            return payload_result
        try:
            parsed = json.loads(turn.content)
        except (TypeError, json.JSONDecodeError):
            return None
        return parsed if isinstance(parsed, dict) else None

    def _prune_tool_result(self, value: Any, *, depth: int = 0) -> Any:
        if depth >= 4:
            if isinstance(value, str):
                return value[:240]
            return value
        if isinstance(value, dict):
            compact: dict[str, Any] = {}
            for key, item in value.items():
                if key == "content" and isinstance(item, list):
                    # Keep only a small slice of textual MCP content blocks; structured data is more useful.
                    item = item[:2]
                if key == "shops" and isinstance(item, list):
                    item = item[:3]
                normalized = self._prune_tool_result(item, depth=depth + 1)
                if normalized in (None, "", [], {}):
                    continue
                compact[str(key)] = normalized
            return compact
        if isinstance(value, list):
            return [
                item
                for item in (
                    self._prune_tool_result(entry, depth=depth + 1)
                    for entry in value[:4]
                )
                if item not in (None, "", [], {})
            ]
        if isinstance(value, str):
            text = value.strip()
            if not text:
                return None
            return text[:240]
        return value

    def _build_query_context(
        self,
        *,
        session_state: AgentSessionState,
        request: ChatRequest,
    ) -> QueryContextDto | None:
        memory = session_state.working_memory
        query_meta = memory.get("last_db_query")
        request_page_size = request.page_size if request.page_size != 5 else None
        query = QueryContextDto(
            keyword=self._string_or_none(
                self._first_non_empty(
                    (query_meta.get("keyword") if isinstance(query_meta, dict) else None),
                    memory.get("keyword"),
                    request.keyword,
                )
            ),
            shop_name=self._string_or_none(
                query_meta.get("shop_name") if isinstance(query_meta, dict) else None
            ),
            title_name=self._string_or_none(
                query_meta.get("title_name") if isinstance(query_meta, dict) else None
            ),
            country_code=self._string_or_none(
                query_meta.get("country_code") if isinstance(query_meta, dict) else None
            ),
            province_code=self._string_or_none(
                self._first_non_empty(
                    (query_meta.get("province_code") if isinstance(query_meta, dict) else None),
                    request.province_code,
                )
            ),
            province_name=self._string_or_none(
                query_meta.get("province_name") if isinstance(query_meta, dict) else None
            ),
            city_code=self._string_or_none(
                self._first_non_empty(
                    (query_meta.get("city_code") if isinstance(query_meta, dict) else None),
                    request.city_code,
                )
            ),
            city_name=self._string_or_none(query_meta.get("city_name") if isinstance(query_meta, dict) else None),
            county_code=self._string_or_none(
                self._first_non_empty(
                    (query_meta.get("county_code") if isinstance(query_meta, dict) else None),
                    request.county_code,
                )
            ),
            county_name=self._string_or_none(query_meta.get("county_name") if isinstance(query_meta, dict) else None),
            has_arcades=self._bool_or_none(query_meta.get("has_arcades") if isinstance(query_meta, dict) else None),
            page=self._int_or_none(query_meta.get("page") if isinstance(query_meta, dict) else None),
            page_size=self._int_or_none(
                self._first_non_empty(
                    (query_meta.get("page_size") if isinstance(query_meta, dict) else None),
                    request_page_size,
                )
            ),
            sort_by=self._string_or_none(query_meta.get("sort_by") if isinstance(query_meta, dict) else None),
            sort_order=self._string_or_none(query_meta.get("sort_order") if isinstance(query_meta, dict) else None),
            sort_title_name=self._string_or_none(
                query_meta.get("sort_title_name") if isinstance(query_meta, dict) else None
            ),
            origin_lng=self._float_or_none(query_meta.get("origin_lng") if isinstance(query_meta, dict) else None),
            origin_lat=self._float_or_none(query_meta.get("origin_lat") if isinstance(query_meta, dict) else None),
            origin_coord_system=self._string_or_none(
                query_meta.get("origin_coord_system") if isinstance(query_meta, dict) else None
            ),
        )
        payload = self._compact_value(query.model_dump(mode="json", exclude_none=True))
        if not payload:
            return None
        return QueryContextDto.model_validate(payload)

    def _build_search_catalog(
        self,
        *,
        session_state: AgentSessionState,
    ) -> SearchCatalogContextDto | None:
        memory = session_state.working_memory
        total = self._int_or_none(self._memory_value(memory, "total"))
        rows = self._shop_rows_from_memory(memory)
        if total is None and not rows:
            return None

        top_shops = [
            SearchCatalogShopDto(
                id=self._int_or_none(row.get("id")),
                name=self._string_or_none(row.get("name")),
                city_name=self._string_or_none(row.get("city_name")),
                county_name=self._string_or_none(row.get("county_name")),
                arcade_count=self._int_or_none(row.get("arcade_count")),
                distance_m=self._int_or_none(row.get("distance_m")),
                detail_sections=self._detail_sections(row),
            )
            for row in rows[:5]
        ]
        payload = SearchCatalogContextDto(total=total, top_shops=top_shops)
        compact = self._compact_value(payload.model_dump(mode="json", exclude_none=True))
        if not compact:
            return None
        return SearchCatalogContextDto.model_validate(compact)

    def _build_shop_details(
        self,
        *,
        session_state: AgentSessionState,
    ) -> list[ShopDetailContextDto]:
        detail_rows = self._shop_rows_from_memory(session_state.working_memory)[:3]
        details: list[ShopDetailContextDto] = []
        for row in detail_rows:
            detail = ShopDetailContextDto(
                id=self._int_or_none(row.get("id")),
                basic=ShopBasicContextDto(
                    id=self._int_or_none(row.get("id")),
                    name=self._string_or_none(row.get("name")),
                    province_name=self._string_or_none(row.get("province_name")),
                    city_name=self._string_or_none(row.get("city_name")),
                    county_name=self._string_or_none(row.get("county_name")),
                    address=self._string_or_none(row.get("address")),
                    arcade_count=self._int_or_none(row.get("arcade_count")),
                    distance_m=self._int_or_none(row.get("distance_m")),
                ),
                hours=self._build_hours_context(row),
                pricing=self._build_pricing_context(row),
                transport=self._build_transport_context(row),
                arcades=self._build_arcade_details(
                    row,
                    token_price_rmb=self._float_or_none(row.get("price")),
                ),
                comment=self._build_comment_context(row),
            )
            compact = self._compact_value(detail.model_dump(mode="json", exclude_none=True))
            if compact:
                details.append(ShopDetailContextDto.model_validate(compact))
        return details

    def _build_route_context(
        self,
        *,
        session_state: AgentSessionState,
    ) -> RouteContextDto | None:
        memory = session_state.working_memory
        route = self._memory_value(memory, "route")
        if not isinstance(route, dict):
            return None
        destination = self._primary_destination(memory)
        payload = RouteContextDto(
            destination_id=self._int_or_none(destination.get("id") if destination else None),
            destination_name=self._string_or_none(destination.get("name") if destination else None),
            provider=self._string_or_none(route.get("provider")),
            mode=self._string_or_none(route.get("mode")),
            distance_m=self._int_or_none(route.get("distance_m")),
            duration_s=self._int_or_none(route.get("duration_s")),
            hint=self._string_or_none(route.get("hint")),
            degraded=route.get("degraded") if isinstance(route.get("degraded"), bool) else None,
            route_kind=self._string_or_none(route.get("route_kind")),
        )
        compact = self._compact_value(payload.model_dump(mode="json", exclude_none=True))
        if not compact:
            return None
        return RouteContextDto.model_validate(compact)

    def _build_transport_context(self, row: dict[str, Any]) -> ShopTransportContextDto | None:
        transport = self._string_or_none(row.get("transport"))
        if transport is None:
            return None
        return ShopTransportContextDto(summary=transport)

    _WEEKDAY_LABELS = {
        "mon": "周一",
        "tue": "周二",
        "wed": "周三",
        "thu": "周四",
        "fri": "周五",
        "sat": "周六",
        "sun": "周日",
    }

    def _weekly_hours_text(self, value: Any) -> str | None:
        """Render per-weekday hours, grouping consecutive days with the same interval."""
        if not isinstance(value, list) or not value:
            return None
        groups: list[tuple[list[str], str]] = []
        for item in value:
            if not isinstance(item, dict):
                return None
            day = self._WEEKDAY_LABELS.get(str(item.get("day")))
            open_text = self._string_or_none(item.get("open"))
            close_text = self._string_or_none(item.get("close"))
            if day is None or open_text is None or close_text is None:
                return None
            interval = f"{open_text}-{close_text.replace('+1 ', '次日')}"
            if groups and groups[-1][1] == interval:
                groups[-1][0].append(day)
            else:
                groups.append(([day], interval))
        if len(groups) == 1:
            return f"每天 {groups[0][1]}"
        return "；".join(
            f"{days[0] if len(days) == 1 else f'{days[0]}至{days[-1]}'} {interval}" for days, interval in groups
        )

    def _build_hours_context(self, row: dict[str, Any]) -> ShopHoursContextDto | None:
        start_raw = row.get("start_time")
        end_raw = row.get("end_time")
        start_hour = self._float_or_none(start_raw)
        end_hour = self._float_or_none(end_raw)
        weekly_text = self._weekly_hours_text(row.get("opening_hours"))
        if start_raw in (None, "") and end_raw in (None, ""):
            if weekly_text is None:
                return None
            # Varying weekly schedules have no single start/end pair.
            return ShopHoursContextDto(
                hours_text=weekly_text,
                open_overnight=any(
                    "+1 " in str(item.get("close") or "")
                    for item in row.get("opening_hours") or []
                    if isinstance(item, dict)
                ),
            )

        start_text = self._format_hour(start_hour)
        end_text = self._format_hour(end_hour)
        hours_text = None
        if start_text and end_text:
            hours_text = f"{start_text}-{end_text}"
        elif start_text:
            hours_text = f"{start_text} 起"
        elif end_text:
            hours_text = f"{end_text} 止"

        open_overnight = None
        if start_hour is not None and end_hour is not None:
            open_overnight = end_hour >= 24 or end_hour < start_hour

        return ShopHoursContextDto(
            start_time=start_raw if isinstance(start_raw, (int, float, str)) else None,
            end_time=end_raw if isinstance(end_raw, (int, float, str)) else None,
            hours_text=hours_text,
            open_overnight=open_overnight,
        )

    def _build_pricing_context(self, row: dict[str, Any]) -> ShopPricingContextDto | None:
        price_raw = row.get("price")
        token_price = self._float_or_none(price_raw)
        if price_raw in (None, "") and token_price is None:
            return None

        token_price_text = None
        if token_price is not None:
            token_price_text = f"{self._format_money(token_price)} 元/币"

        return ShopPricingContextDto(
            price=price_raw if isinstance(price_raw, (int, float, str)) else None,
            token_price_rmb=token_price,
            token_price_text=token_price_text,
        )

    def _build_comment_context(self, row: dict[str, Any]) -> ShopCommentContextDto | None:
        comment = self._string_or_none(row.get("comment"))
        if comment is None:
            return None
        return ShopCommentContextDto(summary=comment)

    def _build_arcade_details(
        self,
        row: dict[str, Any],
        *,
        token_price_rmb: float | None,
    ) -> list[ShopArcadeContextDto]:
        items: list[ShopArcadeContextDto] = []
        for raw in row.get("arcades") or []:
            if not isinstance(raw, dict):
                continue
            coin = self._float_or_none(raw.get("coin"))
            base_play_price = None
            base_play_price_text = None
            if (
                token_price_rmb is not None
                and token_price_rmb > 0
                and coin is not None
                and coin > 0
            ):
                base_play_price = round(token_price_rmb * coin, 2)
                base_play_price_text = f"{self._format_money(base_play_price)} 元/局"
            item = ShopArcadeContextDto(
                title_name=self._string_or_none(raw.get("title_name")),
                quantity=self._int_or_none(raw.get("quantity")),
                version=self._string_or_none(raw.get("version")),
                coin=raw.get("coin") if isinstance(raw.get("coin"), (int, float, str)) else None,
                eacoin=raw.get("eacoin") if isinstance(raw.get("eacoin"), (int, float, str)) else None,
                base_play_price_rmb=base_play_price,
                base_play_price_text=base_play_price_text,
                comment=self._string_or_none(raw.get("comment")),
            )
            compact = self._compact_value(item.model_dump(mode="json", exclude_none=True))
            if compact:
                items.append(ShopArcadeContextDto.model_validate(compact))
            if len(items) >= 12:
                break
        return items

    def _detail_sections(self, row: dict[str, Any]) -> list[str]:
        sections: list[str] = ["basic"]
        if self._string_or_none(row.get("transport")):
            sections.append("transport")
        if (
            row.get("start_time") not in (None, "")
            or row.get("end_time") not in (None, "")
            or self._weekly_hours_text(row.get("opening_hours"))
        ):
            sections.append("hours")
        if row.get("price") not in (None, ""):
            sections.append("pricing")
        if isinstance(row.get("arcades"), list) and row.get("arcades"):
            sections.append("arcades")
        if self._string_or_none(row.get("comment")):
            sections.append("comment")
        return sections

    def _shop_rows_from_memory(self, memory: dict[str, Any]) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        seen: set[int | str] = set()
        shops = self._memory_value(memory, "shops")
        shop = self._memory_value(memory, "shop")
        for raw in [shop, *(shops or [])]:
            if not isinstance(raw, dict):
                continue
            shop_id = self._int_or_none(raw.get("id"))
            key: int | str = shop_id if shop_id is not None else str(raw.get("name") or "").strip().lower()
            if key == "" or key in seen:
                continue
            seen.add(key)
            rows.append(raw)
        return rows

    def _primary_destination(self, memory: dict[str, Any]) -> dict[str, Any] | None:
        rows = self._shop_rows_from_memory(memory)
        if not rows:
            return None
        return rows[0]

    def _string_or_none(self, value: Any) -> str | None:
        if not isinstance(value, str):
            return None
        text = value.strip()
        return text or None

    def _int_or_none(self, value: Any) -> int | None:
        try:
            if value is None or value == "":
                return None
            return int(value)
        except (TypeError, ValueError):
            return None

    def _float_or_none(self, value: Any) -> float | None:
        try:
            if value is None or value == "":
                return None
            return float(value)
        except (TypeError, ValueError):
            return None

    def _format_hour(self, value: float | None) -> str | None:
        if value is None:
            return None
        prefix = "次日" if value >= 24 else ""
        normalized = value % 24
        hour = int(normalized)
        minute = int(round((normalized - hour) * 60))
        if minute == 60:
            hour = (hour + 1) % 24
            minute = 0
        return f"{prefix}{hour:02d}:{minute:02d}"

    def _format_money(self, value: float) -> str:
        return f"{value:.2f}".rstrip("0").rstrip(".")

    def _bool_or_none(self, value: Any) -> bool | None:
        if isinstance(value, bool):
            return value
        return None

    def _first_non_empty(self, *values: Any) -> Any:
        for value in values:
            if value is None:
                continue
            if isinstance(value, str) and not value.strip():
                continue
            return value
        return None

    def _join_location_parts(self, *values: Any) -> str | None:
        parts: list[str] = []
        seen: set[str] = set()
        for value in values:
            text = self._string_or_none(value)
            if text is None or text in seen:
                continue
            seen.add(text)
            parts.append(text)
        if not parts:
            return None
        return " / ".join(parts)

    def _compact_value(self, value: Any) -> Any:
        if isinstance(value, dict):
            compact: dict[str, Any] = {}
            for key, item in value.items():
                normalized = self._compact_value(item)
                if normalized in (None, "", [], {}):
                    continue
                compact[str(key)] = normalized
            return compact
        if isinstance(value, list):
            compact_list = [self._compact_value(item) for item in value]
            return [item for item in compact_list if item not in (None, "", [], {})]
        return value

    def _memory_value(self, memory: dict[str, Any], key: str) -> Any:
        return get_working_memory_artifact(memory, key)
