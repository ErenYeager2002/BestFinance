"""Bounded reasoning recovery; never replay the agent's acting loop."""

import logging

from agentscope.event import (
    ModelCallEndEvent,
    TextBlockDeltaEvent,
    ToolCallStartEvent,
    DataBlockDeltaEvent,
)
from agentscope.message import Msg
from agentscope.model import FinishedReason

logger = logging.getLogger(__name__)


def current_turn_has_tools(agent):
    # Internal continuation hints may be user-role messages after a tool result.
    # The reply id remains stable, so they must not hide earlier side effects.
    for message in agent.state.context:
        if message.id == agent.state.reply_id and any(
            getattr(block, "type", "") in ("tool_call", "tool_result")
            for block in message.content
        ):
            return True
    for message in reversed(agent.state.context):
        if message.role == "user":
            break
        if any(
            getattr(block, "type", "") in ("tool_call", "tool_result")
            for block in message.content
        ):
            return True
    return False


def visible_message(message):
    for block in message.content:
        kind = getattr(block, "type", "")
        if kind == "text" and getattr(block, "text", "").strip():
            return True
        if kind in ("image", "audio", "video", "file", "data"):
            return True
    return False


async def recover_empty_reasoning(agent, call, tool_choice=None):
    """Call reasoning at most twice, retaining context and tool results."""
    reply_id = agent.state.reply_id
    recovered = getattr(agent, "_empty_response_recovered_reply", None) == reply_id
    summary_only = False
    while True:
        useful = False
        interrupted = False
        final = None
        async for event in call(tool_choice="none" if summary_only else tool_choice):
            if isinstance(event, ToolCallStartEvent):
                if summary_only:
                    raise RuntimeError(
                        "模型在续答时再次请求工具，已停止；已有操作未重复执行"
                    )
                useful = True
            elif isinstance(event, TextBlockDeltaEvent):
                useful = useful or bool(event.delta.strip())
            elif isinstance(event, DataBlockDeltaEvent):
                useful = True
            elif isinstance(event, ModelCallEndEvent):
                interrupted = event.finished_reason == FinishedReason.INTERRUPTED
            if isinstance(event, Msg):
                final = event
                useful = useful or visible_message(event)
            else:
                yield event
        if interrupted or useful:
            if final is not None:
                yield final
            return
        if recovered:
            raise RuntimeError(
                "本次未生成有效回复，已尝试恢复一次。已有工具操作不会重复执行，请查看执行步骤。"
            )
        recovered = True
        agent._empty_response_recovered_reply = reply_id
        summary_only = current_turn_has_tools(agent)
        logger.warning(
            "Empty model response; one recovery, summary_only=%s", summary_only
        )
