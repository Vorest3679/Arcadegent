"""Step budgets and safety guards for ReAct loops.

The main agent runs without a step cap (``max_steps=None``) and relies on
per-step timeouts, consecutive identical tool-call detection and automatic
context compaction. Spawned workers receive a generous per-worker cap
(``DEFAULT_WORKER_MAX_STEPS = 64`` by default) via :meth:`RunBudget.child`.
"""

from __future__ import annotations

DEFAULT_WORKER_MAX_STEPS = 64


class LoopGuard:
    """Track loop progression and enforce an optional max step limit."""

    def __init__(self, max_steps: int | None = None) -> None:
        self._max_steps = max(1, max_steps) if max_steps is not None else None
        self._step = 0

    def next(self) -> int:
        if self.exhausted:
            raise RuntimeError("max_steps_reached")
        self._step += 1
        return self._step

    @property
    def bounded(self) -> bool:
        return self._max_steps is not None

    @property
    def exhausted(self) -> bool:
        return self._max_steps is not None and self._step >= self._max_steps


class RunBudget:
    """Loop step budget: unbounded for the main agent, bounded for child workers.

    The root budget defaults to ``max_steps=None`` (unlimited for the main
    agent) and hands each spawned worker a child budget capped at
    ``worker_max_steps`` (default 64).
    """

    def __init__(
        self,
        max_steps: int | None = None,
        *,
        worker_max_steps: int = DEFAULT_WORKER_MAX_STEPS,
    ) -> None:
        self._max_steps = max_steps
        self._worker_max_steps = max(1, worker_max_steps)
        self._guard = LoopGuard(max_steps)

    def child(self, max_steps: int | None = None) -> RunBudget:
        child_max = max_steps if max_steps is not None else self._worker_max_steps
        return RunBudget(child_max, worker_max_steps=self._worker_max_steps)

    @property
    def worker_max_steps(self) -> int:
        return self._worker_max_steps

    @property
    def bounded(self) -> bool:
        return self._guard.bounded

    @property
    def exhausted(self) -> bool:
        return self._guard.exhausted

    def next(self) -> int:
        if self.exhausted:
            raise RuntimeError("max_steps_reached")
        return self._guard.next()


class ConsecutiveToolCallGuard:
    """Trip when the same tool is called consecutively with identical arguments.

    ``limit`` is the forbidden streak length (default 5): up to ``limit - 1``
    consecutive identical ``(tool_name, canonical_args)`` calls are allowed,
    and the ``limit``-th consecutive identical call trips the guard before
    execution. Any call to a different tool or with different arguments resets
    the streak.
    """

    def __init__(self, limit: int | None = 5) -> None:
        self._limit = limit if (limit is not None and limit > 0) else None
        self._last_signature: tuple[str, str] | None = None
        self._streak = 0

    @property
    def limit(self) -> int | None:
        return self._limit

    @property
    def streak(self) -> int:
        return self._streak

    def check_and_record(self, tool_name: str, canonical_args: str) -> bool:
        """Record one attempted tool call; return True when the repeat limit trips."""
        signature = (tool_name, canonical_args)
        if signature == self._last_signature:
            self._streak += 1
        else:
            self._last_signature = signature
            self._streak = 1
        return self._limit is not None and self._streak >= self._limit

    def reset(self) -> None:
        self._last_signature = None
        self._streak = 0
