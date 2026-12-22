import unittest
from datetime import datetime
from types import SimpleNamespace as NS
from qwenpaw.providers.openai_response_provider import OpenAIResponseModelCompat


class Stream:
    def __init__(self, events):
        self.events = events

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass

    def __aiter__(self):
        async def generate():
            for event in self.events:
                yield event

        return generate()


def completed(output):
    return NS(
        type="response.completed",
        response=NS(output=output, usage=None, status="completed"),
    )


def message(text):
    return NS(type="message", id="msg-a", content=[NS(type="output_text", text=text)])


class ResponseParsingTests(unittest.IsolatedAsyncioTestCase):
    async def parse(self, events):
        model = object.__new__(OpenAIResponseModelCompat)
        return [
            c
            async for c in model._parse_stream_response(datetime.now(), Stream(events))
        ]

    async def test_completed_only_text_is_not_lost(self):
        chunks = await self.parse([completed([message("hello")])])
        text = "".join(getattr(b, "text", "") for c in chunks for b in c.content)
        self.assertEqual(text, "hello")

    async def test_streamed_text_is_not_duplicated(self):
        chunks = await self.parse(
            [
                NS(
                    type="response.output_text.delta",
                    item_id="msg-a",
                    content_index=0,
                    delta="hello",
                ),
                completed([message("hello")]),
            ]
        )
        self.assertEqual(
            "".join(getattr(b, "text", "") for c in chunks for b in c.content), "hello"
        )

    async def test_missing_tool_argument_deltas_are_restored(self):
        item = NS(
            type="function_call",
            id="fc-a",
            call_id="call-a",
            name="read_file",
            arguments='{"path":"README.md"}',
        )
        chunks = await self.parse([completed([item])])
        blocks = [b for c in chunks for b in c.content if b.type == "tool_call"]
        self.assertEqual(len(blocks), 1)
        self.assertEqual(blocks[0].name, "read_file")

    async def test_incomplete_is_an_error(self):
        with self.assertRaisesRegex(RuntimeError, "max_output_tokens"):
            await self.parse(
                [
                    NS(
                        type="response.incomplete",
                        response=NS(incomplete_details=NS(reason="max_output_tokens")),
                    )
                ]
            )

    async def test_disconnect_is_not_success(self):
        with self.assertRaisesRegex(RuntimeError, "中断"):
            await self.parse(
                [
                    NS(
                        type="response.output_text.delta",
                        item_id="msg-a",
                        content_index=0,
                        delta="partial",
                    )
                ]
            )


class EmptyRecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def run_case(self, outputs, with_tools=False):
        from qwenpaw.agents.empty_response import recover_empty_reasoning
        from agentscope.message import Msg, TextBlock, ToolResultBlock

        agent = NS(
            state=NS(
                reply_id="turn-a",
                context=[
                    Msg(name="user", role="user", content=[TextBlock(text="test")])
                ],
            )
        )
        if with_tools:
            agent.state.context.append(
                Msg(
                    name="assistant",
                    role="assistant",
                    content=[ToolResultBlock(id="tool-a", name="write", output="done")],
                )
            )
        calls = []

        async def reason(tool_choice=None):
            calls.append(tool_choice)
            for event in outputs[len(calls) - 1]:
                yield event

        events = []
        try:
            async for event in recover_empty_reasoning(agent, reason):
                events.append(event)
        except RuntimeError as exc:
            return calls, events, str(exc)
        return calls, events, None

    async def test_empty_then_answer_retries_once(self):
        from agentscope.message import Msg, TextBlock

        msg = Msg(
            name="assistant", role="assistant", content=[TextBlock(text="answer")]
        )
        calls, events, error = await self.run_case([[], [msg]])
        self.assertEqual(calls, [None, None])
        self.assertIsNone(error)
        self.assertIn(msg, events)

    async def test_two_empty_results_fail(self):
        calls, events, error = await self.run_case([[], []])
        self.assertEqual(len(calls), 2)
        self.assertIn("未生成有效回复", error)

    async def test_post_tool_recovery_disables_tools(self):
        from agentscope.message import Msg, TextBlock

        msg = Msg(name="assistant", role="assistant", content=[TextBlock(text="done")])
        calls, events, error = await self.run_case([[], [msg]], True)
        self.assertEqual(calls, [None, "none"])
        self.assertIsNone(error)

    async def test_post_tool_recovery_rejects_new_tool(self):
        from agentscope.event import ToolCallStartEvent

        event = ToolCallStartEvent(
            reply_id="turn-a", tool_call_id="call-a", tool_call_name="write"
        )
        calls, events, error = await self.run_case([[], [event]], True)
        self.assertEqual(calls, [None, "none"])
        self.assertNotIn(event, events)
        self.assertIn("未重复执行", error)

    async def test_normal_answer_is_not_retried(self):
        from agentscope.message import Msg, TextBlock

        msg = Msg(
            name="assistant", role="assistant", content=[TextBlock(text="answer")]
        )
        calls, _, error = await self.run_case([[msg]])
        self.assertEqual(len(calls), 1)
        self.assertIsNone(error)


class RealReasoningTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_reasoning_thinking_only_then_text(self):
        from unittest.mock import AsyncMock
        from agentscope.agent import Agent
        from agentscope.message import ThinkingBlock, TextBlock, Msg
        from agentscope.model import ChatResponse
        from qwenpaw.agents.empty_response import recover_empty_reasoning
        agent=Agent(name="test",system_prompt="test",model=NS(model="test"))
        agent._prepare_model_input=AsyncMock(return_value={})
        agent._call_model=AsyncMock(side_effect=[ChatResponse(is_last=True,content=[ThinkingBlock(thinking="")]),ChatResponse(is_last=True,content=[TextBlock(text="restored")])])
        events=[e async for e in recover_empty_reasoning(agent,agent._reasoning)]
        self.assertEqual(agent._call_model.await_count,2)
        self.assertTrue(any(isinstance(e,Msg) and e.get_text_content()=="restored" for e in events))
    async def test_real_reasoning_tool_results_retained_and_no_execution(self):
        from unittest.mock import AsyncMock
        from agentscope.agent import Agent
        from agentscope.message import ThinkingBlock, TextBlock, ToolResultBlock, Msg
        from agentscope.model import ChatResponse
        from qwenpaw.agents.empty_response import recover_empty_reasoning
        agent=Agent(name="test",system_prompt="test",model=NS(model="test"))
        result=ToolResultBlock(id="already-written",name="write_file",output="saved")
        agent.state.context.append(Msg(name="test",role="assistant",content=[result]))
        agent._prepare_model_input=AsyncMock(return_value={})
        agent._call_model=AsyncMock(side_effect=[ChatResponse(is_last=True,content=[ThinkingBlock(thinking="")]),ChatResponse(is_last=True,content=[TextBlock(text="completed")])])
        events=[e async for e in recover_empty_reasoning(agent,agent._reasoning)]
        self.assertEqual(agent._call_model.await_args_list[-1].kwargs['tool_choice'],"none")
        self.assertTrue(any(b.id==result.id for m in agent.state.context for b in m.content))
        self.assertTrue(any(isinstance(e,Msg) and e.get_text_content()=="completed" for e in events))


class RecoveryBoundaryTests(unittest.TestCase):
    def test_internal_user_hint_cannot_hide_tool_results(self):
        from qwenpaw.agents.empty_response import current_turn_has_tools
        from agentscope.message import Msg, TextBlock, ToolResultBlock
        agent=NS(state=NS(reply_id="turn-a",context=[
            Msg(id="turn-a",name="test",role="assistant",content=[ToolResultBlock(id="done",name="write",output="saved")]),
            Msg(name="user",role="user",content=[TextBlock(text="internal continuation")])]))
        self.assertTrue(current_turn_has_tools(agent))
