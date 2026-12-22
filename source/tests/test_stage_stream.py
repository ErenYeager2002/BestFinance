"""Console model transport recovery. Uses scripted streams and no network."""
import unittest
from contextlib import aclosing
from uuid import uuid4

from agentscope.message import TextBlock, ThinkingBlock, ToolCallBlock
from agentscope.model._model_response import ChatResponse, FinishedReason
from qwenpaw.providers.fallback_chat_model import FallbackChatModel
from qwenpaw.providers.retry_chat_model import RetryChatModel, RetryConfig
from qwenpaw.providers.stream_progress import guarded_console_stream


def part(block, final=False, reason=FinishedReason.COMPLETED):
    return ChatResponse(content=[block], is_last=final, finished_reason=reason)


class Provider:
    def __init__(self, *attempts):
        self.model = "test-" + uuid4().hex
        self.calls = 0
        self.attempts = attempts

    async def __call__(self, **kwargs):
        script = self.attempts[self.calls]
        self.calls += 1
        async def stream():
            for item in script:
                if isinstance(item, Exception):
                    raise item
                yield item
        return stream()


def retry(provider, attempts=1):
    return RetryChatModel(
        provider,
        retry_config=RetryConfig(enabled=bool(attempts), max_retries=attempts, backoff_base=0.001, backoff_cap=0.001),
    )


async def call(model):
    stream = await model(messages=[])
    async with aclosing(stream):
        async for msg in stream:
            yield msg


async def collect(model, started=False):
    return [r async for r in guarded_console_stream(call(model), lambda: started)]


class StageAwareStreamTest(unittest.IsolatedAsyncioTestCase):
    async def test_pre_action_retries_without_leaking_partial_tool_or_thinking(self):
        first = [part(ThinkingBlock(thinking="failed prefix")), part(ToolCallBlock(id="test-call", name="send_mail", input="{")), ConnectionError()]
        final = [part(TextBlock(text="done")), part(TextBlock(text="done"), True)]
        provider = Provider(first, final)
        rows = await collect(retry(provider))
        self.assertEqual(provider.calls, 2)
        self.assertEqual([r.content[0].text for r in rows], ["done","done"])

    async def test_pre_action_eof_uses_configured_fallback(self):
        primary = Provider([part(ToolCallBlock(id="test-call", name="write_file", input="{"))])
        good = ToolCallBlock(id="test-call", name="read_file", input='{"path":"test"}')
        backup = Provider([part(good), part(good, True)])
        rows = await collect(FallbackChatModel([retry(primary,0),retry(backup,0)]))
        self.assertEqual((primary.calls,backup.calls), (1,1))
        self.assertEqual([r.content[0].name for r in rows],["read_file","read_file"])

    async def test_body_prevents_replay(self):
        primary = Provider([part(TextBlock(text="already visible")), ConnectionError()])
        backup = Provider()
        seen = []
        with self.assertRaises(ConnectionError):
            async for r in guarded_console_stream(call(FallbackChatModel([retry(primary),retry(backup)])),lambda:False):
                seen.append(r.content[0].text)
        self.assertEqual(seen,["already visible"])
        self.assertEqual((primary.calls,backup.calls), (1,0))

    async def test_confirmed_effect_ends_action_mode_after_drop(self):
        primary = Provider([part(ThinkingBlock(thinking="in progress")), ConnectionError()])
        backup = Provider()
        with self.assertRaises(ConnectionError) as raised:
            await collect(FallbackChatModel([retry(primary),retry(backup)]), started=True)
        self.assertTrue(raised.exception.console_model_stream_interrupted)
        self.assertEqual((primary.calls,backup.calls), (1,0))

    async def test_uncertain_interrupted_final_call_never_dispatched(self):
        primary = Provider([part(ToolCallBlock(id="test-call", name="send",input="{"), True, FinishedReason.INTERRUPTED)])
        with self.assertRaisesRegex(RuntimeError, "未提交"):
            await collect(retry(primary))
        self.assertEqual(primary.calls,1)

    async def test_explicit_interrupt_also_stops_backup_chain(self):
        primary = Provider([ConnectionError()])
        second = Provider([part(ToolCallBlock(id="x", name="send", input="{"), True, FinishedReason.INTERRUPTED)])
        third = Provider()
        with self.assertRaisesRegex(RuntimeError, "未提交"):
            await collect(FallbackChatModel([retry(primary,0),retry(second,0),retry(third)]))
        self.assertEqual((primary.calls,second.calls,third.calls),(1,1,0))

    async def test_nonconsole_keeps_existing_policy(self):
        primary = Provider([part(ThinkingBlock(thinking="before")), ConnectionError()])
        emitted = []
        with self.assertRaises(ConnectionError):
            async for item in call(retry(primary)):
                emitted.append(item.content[0].thinking)
        self.assertEqual((emitted,primary.calls), (["before"],1))


if __name__ == "__main__":
    unittest.main()
