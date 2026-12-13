"""Compatibility alias for :class:`app.agent.context.assembler.ContextAssembler`."""

from __future__ import annotations

from app.agent.context.assembler import BuiltContext, ContextAssembler

ContextBuilder = ContextAssembler

__all__ = ["BuiltContext", "ContextAssembler", "ContextBuilder"]
