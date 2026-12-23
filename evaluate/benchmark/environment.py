"""Production container with explicit, isolated evaluation dependencies."""
from copy import deepcopy
from dataclasses import asdict
import asyncio
from contextlib import aclosing
from time import perf_counter
from uuid import uuid4

from app.agent.llm.provider_adapter import ProviderAdapter
from app.agent.llm.streaming import StreamDone
from app.agent.runtime.session_state import AgentSessionState, client_can_access, client_matches_list_scope
from app.agent.tools.mcp_gateway import MCPToolGateway
from app.core.config import Settings
from app.core.container import build_container
from app.services.chat.chat_session_summary import summary_record_from_state
from app.session.models import utc_now_iso


class BudgetExceeded(RuntimeError):
    pass


class MemorySessions:
    def __init__(self):
        self.states = {}

    def health(self):
        return {"backend": "memory", "rows": len(self.states)}

    def get_or_create_session(self, session_id):
        return deepcopy(self.states.get(session_id) or AgentSessionState(session_id=session_id))

    def get_session_unscoped(self, session_id):
        state = self.states.get(session_id)
        return deepcopy(state) if state is not None else None

    def get_session(self, session_id, *, client_id=None):
        state = self.states.get(session_id)
        return deepcopy(state) if state and client_can_access(state.client_id, client_id) else None

    def save_session(self, state):
        self.states[state.session_id] = deepcopy(state)

    def get_session_for_display(self, session_id, *, client_id=None):
        return self.get_session(session_id, client_id=client_id)

    def list_session_summaries(self, *, limit=50, client_id=None):
        states = sorted([s for s in self.states.values() if client_matches_list_scope(s.client_id, client_id)],
                        key=lambda s: s.updated_at, reverse=True)[:limit]
        return [summary_record_from_state(s) for s in states]

    def delete_session(self, session_id, *, client_id=None):
        if self.get_session(session_id, client_id=client_id) is None:
            return False
        del self.states[session_id]
        return True


class Budget:
    def __init__(self, limit):
        self.limit = limit
        self.used = 0

    def reserve(self):
        if self.used >= self.limit:
            raise BudgetExceeded("request_budget_exhausted")
        self.used += 1


class RecordedProvider(ProviderAdapter):
    def __init__(self, profile, budget, per_attempt, interval, write, attempt_id, role="agent"):
        super().__init__(profile)
        self.budget, self.per_attempt, self.interval = budget, per_attempt, interval
        self.write, self.attempt_id, self.role = write, attempt_id, role
        self.calls, self.records = 0, []

    async def refresh_model_metadata(self, *, force: bool = False):
        # Evaluation enforces strict per-request HTTP budgets; skip unbudgeted /models probes.
        return {}

    async def complete(self, **kwargs):
        record = await self._begin(kwargs)
        start = perf_counter()
        try:
            response = await super().complete(**kwargs)
            record = {**record, "response": asdict(response)}
            return response
        except BaseException as exc:
            record = {**record, "response": {"error": {"type": type(exc).__name__}, "usage": {}}}
            raise
        finally:
            self._finish(record, start)

    async def stream(self, **kwargs):
        # The runtime streams main-agent calls; budget and evidence must match complete().
        record = await self._begin(kwargs)
        start = perf_counter()
        try:
            async with aclosing(super().stream(**kwargs)) as events:
                async for event in events:
                    if isinstance(event, StreamDone):
                        record = {**record, "response": asdict(event.response)}
                    yield event
        except BaseException as exc:
            if "response" not in record:
                record = {**record, "response": {"error": {"type": type(exc).__name__}, "usage": {}}}
            raise
        finally:
            self._finish(record, start)

    async def _begin(self, kwargs):
        if self.calls >= self.per_attempt:
            raise BudgetExceeded("attempt_call_budget_exhausted")
        if self.interval:
            await asyncio.sleep(self.interval)
        self.budget.reserve()
        self.calls += 1
        record = {"attempt_id": self.attempt_id, "role": self.role, "call_index": self.calls,
                  "evidence_id": f"{self.attempt_id}/{self.role}/{uuid4().hex}",
                  "requested_model": self._config.model, "api_mode": self._config.api_mode,
                  "request": kwargs}
        self.write("requests", record)
        return record

    def _finish(self, record, start):
        record["duration_ms"] = (perf_counter() - start) * 1000
        self.records.append(record)
        self.write("calls", record)


class RecordedEvents:
    """Run publisher that records evaluation events and enforces the tool budget."""

    def __init__(self, write, attempt_id, session_id, tool_limit):
        self.write, self.attempt_id, self.session_id, self.tool_limit = write, attempt_id, session_id, tool_limit
        self.tools = 0
        self.next_id = 1

    def publish(self, event_name, data=None, *, output_id=None):
        if event_name == "tool.started":
            if self.tools >= self.tool_limit:
                raise BudgetExceeded("tool_budget_exhausted")
            self.tools += 1
        event = {"id": self.next_id, "session_id": self.session_id, "event": event_name,
                 "at": utc_now_iso(), "data": dict(data or {})}
        if output_id is not None:
            event["output_id"] = output_id
        self.next_id += 1
        self.write("events", {"attempt_id": self.attempt_id, "event": event})


def environment(config, model, budget, directory, attempt_id, write, session_id):
    provider = RecordedProvider(model, budget, config.per_attempt, config.interval_s, write, attempt_id)
    sessions = MemorySessions()
    # Construct Settings directly: Settings.from_env() would load production .env.
    amap_key = config.values.get("EVAL_AMAP_API_KEY", "") if config.map_mode == "live" else ""
    amap_timeout = min(8, config.wall_s)
    settings = Settings(
        env="evaluation", data_jsonl_path=config.data, agent_worker_max_steps=config.per_attempt,
        arcade_geo_cache_path=directory / "geo-cache.json", arcade_geo_sync_limit=0,
        amap_api_key=amap_key, amap_timeout_seconds=amap_timeout,
    )
    # Avoid synchronous geocoding inside DTO mapping; route REST remains opt-in.
    from app.agent.plugins import CoreConfig
    from app.domain.arcade.plugin import AMapSettings, ArcadeConfig
    from app.services.arcade.arcade_geo_resolver import ArcadeGeoResolver, ArcadeGeoResolverConfig
    from app.services.arcade.arcade_payload_mapper import ArcadePayloadMapper
    from pydantic import SecretStr
    mapper = ArcadePayloadMapper(geo_resolver=ArcadeGeoResolver(config=ArcadeGeoResolverConfig(
        api_key="", base_url="https://fixture.invalid", cache_path=directory / "geo-cache.json",
        request_timeout_seconds=1, sync_limit=0, max_workers=1)))
    # Evaluation passes its own plugin configs instead of reading plugins.yaml
    # with the production environment.
    plugin_configs = {
        "core": CoreConfig(),
        "arcade": ArcadeConfig(amap=AMapSettings(api_key=SecretStr(amap_key), timeout_seconds=amap_timeout)),
    }
    container = build_container(
        settings,
        plugin_configs=plugin_configs,
        session_store=sessions,
        provider_adapter=provider,
        mcp_tool_gateway=MCPToolGateway(servers=[]),
        arcade_payload_mapper=mapper,
    )
    events = RecordedEvents(write, attempt_id, session_id, config.max_tools)
    return container, provider, events
