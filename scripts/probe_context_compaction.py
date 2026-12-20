"""Standalone live-model probe for near-context-limit memory compaction.

Independent of ``evaluate/``: reads ``LLM_*`` settings from the project ``.env``
(or process environment), drives the production ``ProviderAdapter``,
``ContextCompactor``, ``ContextRenderer`` and ``ContextAssembler`` against the
configured live model, and checks that:

1. ``GET {base_url}/models`` metadata discovery reports ``context_window`` (if supported).
2. Crossing the 85% compaction threshold triggers a silent compaction call.
3. The live model returns a concise short summary (shorter than the original
   history by ``--max-summary-ratio``) while preserving a unique marker fact.
4. A follow-up turn built strictly from the compacted Layer-2/Layer-3 anchor
   still recalls that marker fact.

Usage:
    backend/.venv/bin/python scripts/probe_context_compaction.py
    backend/.venv/bin/python scripts/probe_context_compaction.py --show-summary
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.agent.context.assembler import ContextAssembler  # noqa: E402
from app.agent.context.compaction import ContextCompactor, DEFAULT_COMPACTION_THRESHOLD  # noqa: E402
from app.agent.context.prompt_loader import PromptLoader  # noqa: E402
from app.agent.context.renderer import (  # noqa: E402
    CONTEXT_UPDATES_KEY,
    ContextRenderer,
    is_completed_compaction_turn,
)
from app.agent.llm.model_gateway import ThinkRequest  # noqa: E402
from app.agent.llm.provider_adapter import ProviderAdapter  # noqa: E402
from app.agent.runtime.session_state import AgentSessionState, AgentTurn  # noqa: E402
from app.agent.subagents.roster import AgentDefinition  # noqa: E402
from app.agent_host.llm import resolve_llm_config  # noqa: E402
from app.core.config import Settings  # noqa: E402
from app.infra.db.local import InMemorySessionStateRepository  # noqa: E402


class _InlinePromptLoader(PromptLoader):
    def __init__(self, base: str, agent: str) -> None:
        self._base = base
        self._agent = agent

    def base_prompt(self) -> str:
        return self._base

    def agent_prompt(self, subagent: AgentDefinition) -> str:
        _ = subagent
        return self._agent


@dataclass(frozen=True)
class CompactionProbeReport:
    status: str
    model: str
    discovered_context_window: int | None = None
    probe_context_window: int = 1000
    threshold_ratio: float = DEFAULT_COMPACTION_THRESHOLD
    history_chars: int = 0
    summary_chars: int = 0
    compression_ratio: float | None = None
    retained_marker: bool = False
    followup_recalled_marker: bool = False
    error: str | None = None
    summary: str | None = None


def build_probe_state(
    *,
    marker: str,
    reported_input_tokens: int,
    filler_repeats: int = 12,
) -> tuple[AgentSessionState, int]:
    """Build a verbose multi-turn conversation near the synthetic token limit."""
    state = AgentSessionState(session_id=f"s_probe_{uuid4().hex[:8]}", active_subagent="main_agent")
    filler = (
        "以下是历史检索与讨论背景记录，用于模拟较长多轮对话中的冗余上下文信息，"
        "包含多个候选地点、营业时间说明、交通换乘细节以及用户的多次补充说明。"
    ) * max(1, filler_repeats)
    turns = [
        AgentTurn(
            role="user",
            content=f"我在规划周末行程，关键确认暗号是 {marker}，只看距离地铁站步行 10 分钟内的地点。{filler}",
            agent="main_agent",
            scope="conversation",
            payload={CONTEXT_UPDATES_KEY: ['runtime_state.city has updated:"上海"']},
        ),
        AgentTurn(
            role="assistant",
            content=f"已记录暗号 {marker} 与步行 10 分钟内的筛选条件，并整理了第一批候选说明。{filler}",
            agent="main_agent",
            scope="conversation",
            payload={"final": True},
        ),
        AgentTurn(
            role="user",
            content=f"请继续保留暗号 {marker}，并排除周日不营业的选项。{filler}",
            agent="main_agent",
            scope="conversation",
        ),
        AgentTurn(
            role="assistant",
            content="",
            agent="main_agent",
            scope="conversation",
            payload={
                "model": {
                    "step": 1,
                    "status": "completed",
                    "usage": {
                        "input_tokens": reported_input_tokens,
                        "output_tokens": 50,
                        "total_tokens": reported_input_tokens + 50,
                    },
                    "tool_calls": [],
                    "transcript": {"chat_message": {"role": "assistant", "content": "已更新排除条件。"}},
                }
            },
        ),
        AgentTurn(
            role="assistant",
            content="已更新排除条件，当前仍保留你的关键暗号与筛选偏好。",
            agent="main_agent",
            scope="conversation",
            payload={"final": True},
        ),
    ]
    state.turns.extend(turns)
    state.working_memory = {"_context_snapshots": {"conversation": {"city": '"上海"'}}}
    history_chars = sum(len(turn.content) for turn in turns)
    return state, history_chars


async def run_probe(
    adapter: ProviderAdapter,
    *,
    model_name: str,
    probe_context_window: int = 1000,
    threshold_ratio: float = DEFAULT_COMPACTION_THRESHOLD,
    max_summary_ratio: float = 0.5,
    filler_repeats: int = 12,
    include_summary: bool = False,
) -> CompactionProbeReport:
    """Run one live near-limit compaction + recall probe through production components."""
    discovered_window: int | None = None
    if adapter.enabled:
        await adapter.refresh_model_metadata()
        discovered_window = adapter.context_window_tokens

    profile = AgentDefinition(name="main_agent", prompt="main_agent.md", role="entry", allowed_tools=[])
    assembler = ContextAssembler(
        prompt_loader=_InlinePromptLoader(
            base="You are a concise assistant.",
            agent="Follow compaction instructions faithfully without calling tools.",
        )
    )
    renderer = ContextRenderer()
    compactor = ContextCompactor(
        provider_adapter=adapter,
        context_renderer=renderer,
        session_store=InMemorySessionStateRepository(),
        context_window_tokens=probe_context_window,
        threshold_ratio=threshold_ratio,
    )
    marker = f"arcade-cmp-{uuid4().hex[:8]}"
    reported_input_tokens = max(1, int(probe_context_window * threshold_ratio)) + 50
    state, history_chars = build_probe_state(
        marker=marker,
        reported_input_tokens=reported_input_tokens,
        filler_repeats=filler_repeats,
    )

    pre_ctx = assembler.build(session_state=state, request=None, subagent=profile)
    think_req = ThinkRequest(
        instructions=pre_ctx.instructions,
        messages=pre_ctx.messages,
        tools=[],
        model=model_name,
        hints={"active_subagent": "main_agent"},
    )
    trigger = await compactor.check_threshold(state=state, request=think_req)
    if trigger is None:
        return CompactionProbeReport(
            status="failed",
            model=model_name,
            discovered_context_window=discovered_window,
            probe_context_window=probe_context_window,
            threshold_ratio=threshold_ratio,
            history_chars=history_chars,
            error="compaction_threshold_not_triggered",
        )

    compacted = await compactor.compact(
        state=state,
        request=think_req,
        trigger=trigger,
        publish_events=False,
    )
    if not compacted:
        return CompactionProbeReport(
            status="failed",
            model=model_name,
            discovered_context_window=discovered_window,
            probe_context_window=probe_context_window,
            threshold_ratio=threshold_ratio,
            history_chars=history_chars,
            error="compaction_call_failed",
        )

    anchor = next((t for t in reversed(state.turns) if is_completed_compaction_turn(t)), None)
    summary = anchor.content.strip() if anchor is not None else ""
    summary_chars = len(summary)
    ratio = round(summary_chars / history_chars, 4) if history_chars > 0 else None
    retained_marker = marker in summary
    if summary_chars == 0 or summary_chars >= int(history_chars * max_summary_ratio):
        return CompactionProbeReport(
            status="failed",
            model=model_name,
            discovered_context_window=discovered_window,
            probe_context_window=probe_context_window,
            threshold_ratio=threshold_ratio,
            history_chars=history_chars,
            summary_chars=summary_chars,
            compression_ratio=ratio,
            retained_marker=retained_marker,
            error="compaction_summary_not_short",
            summary=summary if include_summary else None,
        )
    if not retained_marker:
        return CompactionProbeReport(
            status="failed",
            model=model_name,
            discovered_context_window=discovered_window,
            probe_context_window=probe_context_window,
            threshold_ratio=threshold_ratio,
            history_chars=history_chars,
            summary_chars=summary_chars,
            compression_ratio=ratio,
            retained_marker=False,
            error="compaction_marker_lost",
            summary=summary if include_summary else None,
        )

    state.turns.append(
        AgentTurn(
            role="user",
            content="请只回复之前约定的关键确认暗号，不要添加多余解释。",
            agent="main_agent",
            scope="conversation",
        )
    )
    post_ctx = assembler.build(session_state=state, request=None, subagent=profile)
    followup = await adapter.complete(
        instructions=post_ctx.instructions,
        messages=post_ctx.messages,
        tools=[],
        runtime_hints={"active_subagent": "main_agent"},
    )
    recalled = followup.error is None and marker in (followup.text or "")
    return CompactionProbeReport(
        status="passed" if recalled else "failed",
        model=model_name,
        discovered_context_window=discovered_window,
        probe_context_window=probe_context_window,
        threshold_ratio=threshold_ratio,
        history_chars=history_chars,
        summary_chars=summary_chars,
        compression_ratio=ratio,
        retained_marker=retained_marker,
        followup_recalled_marker=recalled,
        error=None if recalled else "compaction_followup_recall_failed",
        summary=summary if include_summary else None,
    )


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="探测真实 LLM 在接近上下文上限时是否返回精炼短摘要并可继续召回")
    parser.add_argument("--context-window", type=int, default=1000, help="用于触发 85% 压缩的模拟窗口 token 数（默认 1000）")
    parser.add_argument("--threshold", type=float, default=DEFAULT_COMPACTION_THRESHOLD, help="压缩触发阈值（默认 0.85）")
    parser.add_argument("--max-summary-ratio", type=float, default=0.5, help="允许摘要长度占原历史字符数的最大比例（默认 0.5）")
    parser.add_argument("--filler-repeats", type=int, default=12, help="模拟冗余历史的重复次数（默认 12）")
    parser.add_argument("--show-summary", action="store_true", help="在输出 JSON 中打印生成的摘要文本")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    settings = Settings.from_env()
    llm_config = resolve_llm_config(settings)
    adapter = ProviderAdapter(llm_config)
    if not adapter.enabled:
        print(
            json.dumps(
                {"status": "skipped", "error": "LLM_API_KEY is not configured or provider profile is disabled"},
                ensure_ascii=False,
                indent=2,
            )
        )
        return 2

    report = asyncio.run(
        run_probe(
            adapter,
            model_name=llm_config.model,
            probe_context_window=args.context_window,
            threshold_ratio=args.threshold,
            max_summary_ratio=args.max_summary_ratio,
            filler_repeats=args.filler_repeats,
            include_summary=args.show_summary,
        )
    )
    payload: dict[str, Any] = {k: v for k, v in asdict(report).items() if v is not None}
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0 if report.status == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
