"""Application facade over the generic agent execution kernel.

``AgentKernel`` knows turns, tools, model calls and workers, but not
``ChatRequest`` / ``ChatResponse``. This facade maps the application request to
``TurnInput``, runs one kernel turn and returns the domain-projected response.
"""

from __future__ import annotations

from typing import cast

from app.agent.artifacts.sink import ArtifactSink
from app.agent.context.assembler import ContextAssembler
from app.agent.context.compaction import ContextCompactor, DEFAULT_COMPACTION_THRESHOLD
from app.agent.context.renderer import ContextRenderer
from app.agent.llm.provider_adapter import ProviderAdapter
from app.agent.runtime.budget import DEFAULT_WORKER_MAX_STEPS
from app.agent.runtime.domain_port import TurnDomain
from app.agent.runtime.events import RunPublisher
from app.agent.runtime.kernel import AgentKernel, TurnInput
from app.agent.runtime.ports import SessionStore
from app.agent.skills.registry import SkillRegistry
from app.agent.subagents.subagent_builder import SubAgentBuilder
from app.agent.tools.registry import ToolRegistry
from app.protocol.messages import ChatRequest, ChatResponse


class ReactRuntime(AgentKernel):
    """Arcade chat facade: request/response mapping around the generic kernel."""

    def __init__(
        self,
        *,
        context_builder: ContextAssembler,
        subagent_builder: SubAgentBuilder,
        tool_registry: ToolRegistry,
        provider_adapter: ProviderAdapter,
        session_store: SessionStore,
        worker_max_steps: int = DEFAULT_WORKER_MAX_STEPS,
        step_timeout_seconds: float | None = 180.0,
        max_consecutive_same_tool_calls: int | None = 5,
        context_window_tokens: int | None = None,
        compaction_threshold: float = DEFAULT_COMPACTION_THRESHOLD,
        skill_registry: SkillRegistry | None = None,
        domain: TurnDomain | None = None,
        artifacts: ArtifactSink | None = None,
        context_renderer: ContextRenderer | None = None,
        compactor: ContextCompactor | None = None,
    ) -> None:
        super().__init__(
            context_builder=context_builder,
            subagent_builder=subagent_builder,
            tool_registry=tool_registry,
            provider_adapter=provider_adapter,
            session_store=session_store,
            worker_max_steps=worker_max_steps,
            step_timeout_seconds=step_timeout_seconds,
            max_consecutive_same_tool_calls=max_consecutive_same_tool_calls,
            context_window_tokens=context_window_tokens,
            compaction_threshold=compaction_threshold,
            skill_registry=skill_registry,
            domain=domain,
            artifacts=artifacts,
            context_renderer=context_renderer,
            compactor=compactor,
        )

    async def run_chat(
        self,
        request: ChatRequest,
        *,
        events: RunPublisher,
        provider_adapter: ProviderAdapter | None = None,
    ) -> ChatResponse:
        """Run one application chat turn and return its projected response."""
        serialized_images = tuple(
            image.model_dump(mode="json", exclude_none=True)
            for image in request.images
        )
        turn = TurnInput(
            session_id=request.session_id,
            client_id=request.client_id,
            message=request.message,
            request=request,
            # Exclude raw image payloads from request_payload so hints and
            # working memory never duplicate multi-megabyte base64 strings.
            request_payload=request.model_dump(mode="json", exclude={"images"}),
            images=serialized_images,
            # ChatRunService resolves the session default; direct kernel users
            # keep the agent's YAML default when no choice is carried.
            reasoning_effort=request.reasoning_effort,
        )
        result = await self.run_turn(turn, events=events, provider_adapter=provider_adapter)
        return cast(ChatResponse, result.response)
