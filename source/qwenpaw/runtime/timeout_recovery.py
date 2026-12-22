"""Finish a console reply from existing tool results after a model-stream timeout."""
import logging
from contextlib import aclosing
from uuid import uuid4

from agentscope.event import TextBlockStartEvent, TextBlockDeltaEvent, TextBlockEndEvent
from agentscope.message import TextBlock, ToolCallBlock, UserMsg

from ..schemas import MessageType
from .heartbeat import _iter_with_heartbeat, _HEARTBEAT_TICK, HEARTBEAT_INTERVAL_SECONDS

logger = logging.getLogger(__name__)


def has_tool_result(envelope):
    return any(msg.type == MessageType.PLUGIN_CALL_OUTPUT for msg in envelope.response.output)


async def show_text(agent, envelope, text, usage=None):
    block = TextBlock(id=uuid4().hex, text=text)
    agent._save_to_context([block], usage)
    identity = dict(reply_id=agent.state.context[-1].id, block_id=block.id)
    for event in (TextBlockStartEvent(**identity), TextBlockDeltaEvent(**identity, delta=text),
                  TextBlockEndEvent(**identity)):
        async for item in envelope.translate_event(event):
            yield item


async def answer_from_results(agent):
    inputs = await agent._prepare_model_input()
    # This is a single model inference, outside the agent action loop.
    messages = [*inputs["messages"], UserMsg(name="user", content=(
        "上一段模型输出中断。请接着回答原问题，只依据对话中已有的工具结果。"
        "保留前面已经给出的正文，只补充未完成的回答。区分已完成、失败和仍未执行的事项；缺少结果就说明尚未完成。不要调用工具。"
    ))]
    output = await agent._call_model(messages=messages, tools=[], tool_choice=None)
    if hasattr(output, "__aiter__"):
        final = None
        async with aclosing(output):
            async for chunk in output:
                if chunk.is_last:
                    final = chunk
    else:
        final = output
    if final is None or any(isinstance(b, ToolCallBlock) for b in final.content):
        raise RuntimeError("模型续答未返回完整文字，先前的工具结果已保留")
    text = "".join(b.text for b in final.content if isinstance(b, TextBlock)).strip()
    reason = getattr(final.finished_reason, "value", final.finished_reason)
    if not text or reason != "completed":
        raise RuntimeError("模型续答未完成，先前的工具结果已保留")
    yield text, final.usage


async def resume_answer(agent, envelope):
    logger.info("Console model stream interrupted: resuming answer from tool results")
    async for item in show_text(agent, envelope, "模型回复中断，已保留本轮工具结果，正在续答。\n\n"):
        yield item
    async for result in _iter_with_heartbeat(answer_from_results(agent), HEARTBEAT_INTERVAL_SECONDS):
        if result is _HEARTBEAT_TICK:
            async for item in envelope.heartbeat():
                yield item
        else:
            async for item in show_text(agent, envelope, *result):
                yield item
