# -*- coding: utf-8 -*-
"""Shared stream-progress semantics for model wrappers."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from contextvars import ContextVar
from typing import Any

from agentscope.message import (
    Base64Source,
    DataBlock,
    TextBlock,
    ThinkingBlock,
    ToolCallBlock,
    URLSource,
)


def _mapping_has_meaningful_content(block: Mapping[str, Any]) -> bool:
    """Return whether a serialized content block carries real payload."""
    block_type = block.get("type")
    if block_type == "text":
        return bool((block.get("text") or "").strip())
    if block_type == "thinking":
        return bool((block.get("thinking") or "").strip())
    if block_type in {"tool_call", "tool_use"}:
        return bool(block.get("name") or block.get("input"))
    if block_type == "data":
        source = block.get("source")
        if isinstance(source, Mapping):
            return bool(source.get("data") or source.get("url"))
        return bool(block.get("data") or block.get("url"))
    return bool(block)


def _block_has_meaningful_content(block: Any) -> bool:
    """Return whether one native or serialized block carries payload."""
    if isinstance(block, TextBlock):
        meaningful = bool((block.text or "").strip())
    elif isinstance(block, ThinkingBlock):
        meaningful = bool((block.thinking or "").strip())
    elif isinstance(block, ToolCallBlock):
        meaningful = bool(block.name or block.input)
    elif isinstance(block, DataBlock):
        if isinstance(block.source, Base64Source):
            meaningful = bool(block.source.data)
        elif isinstance(block.source, URLSource):
            meaningful = bool(block.source.url)
        else:
            meaningful = False
    elif isinstance(block, Mapping):
        meaningful = _mapping_has_meaningful_content(block)
    else:
        meaningful = bool(block)
    return meaningful


def has_meaningful_stream_content(content: Any) -> bool:
    """Return whether stream content represents visible model progress."""
    if isinstance(content, Sequence) and not isinstance(
        content,
        (str, bytes, bytearray),
    ):
        return any(_block_has_meaningful_content(block) for block in content)
    return _block_has_meaningful_content(content)

# Bound only while advancing an ordinary console chat. A callback observes the
# current turn, including operations dispatched by a sibling heartbeat task.
_console_effects: ContextVar[Callable[[], bool] | None] = ContextVar(
    "qwenpaw_console_stream_effects", default=None,
)


async def guarded_console_stream(stream, effects):
    """Bind protection per anext, resetting before yielding to SSE consumers."""
    try:
        while True:
            token = _console_effects.set(effects)
            try:
                item = await anext(stream)
            except StopAsyncIteration:
                return
            finally:
                _console_effects.reset(token)
            yield item
    finally:
        await stream.aclose()


def stop_action_retry(exc: Exception) -> bool:
    effects = _console_effects.get()
    if effects is None or not effects():
        return False
    from .model_error_policy import classify_model_error

    if classify_model_error(exc).kind == "transient":
        # Only exceptions observed at the provider boundary can trigger a
        # text-only inference; an exception inside a business tool cannot.
        exc.console_model_stream_interrupted = True
    return True


def _provisional(block):
    kind = block.get("type") if isinstance(block, Mapping) else getattr(block, "type", None)
    return kind in {"thinking", "tool_call", "tool_use"}


class InterruptedModelStream(RuntimeError):
    """Provider explicitly ended the response as interrupted; never replay it."""


class StreamAttempt:
    """Hold an unfinished tool call or reasoning prefix within its own attempt."""

    def __init__(self):
        self.committed = False
        self.prefix = []
        self.console = _console_effects.get() is not None
        self.terminal = False

    def accept(self, chunk):
        self.terminal = bool(chunk.is_last)
        if self.console and self.terminal and getattr(chunk, "finished_reason", None) == "interrupted":
            # An explicitly interrupted response may contain an incomplete call.
            raise InterruptedModelStream("模型流已中断，未提交剩余的工具调用")
        meaningful = has_meaningful_stream_content(chunk.content)
        if not self.console or self.committed:
            self.committed |= meaningful
            yield chunk
            return
        visible = any(not _provisional(b) and _block_has_meaningful_content(b) for b in chunk.content)
        if not visible and not self.terminal:
            if chunk.content:
                self.prefix.append(chunk)
            return
        self.committed = True
        yield from self.prefix
        self.prefix.clear()
        yield chunk

    def require_terminal(self):
        if self.console and not self.terminal:
            raise ConnectionError("Model stream closed before the final response.")
