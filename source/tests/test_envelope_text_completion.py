"""Streaming text must survive rotation before its delayed END event."""
import unittest
from types import SimpleNamespace

from qwenpaw.runtime.envelope import Envelope


class TextCompletionTests(unittest.IsolatedAsyncioTestCase):
    async def replay(self, events):
        envelope = Envelope("offline-regression")
        output = []
        for kind, fields in events:
            async for obj in envelope.translate_event(
                SimpleNamespace(type=kind, **fields)
            ):
                output.append(obj.model_dump(mode="json"))
        async for obj in envelope.finalize():
            output.append(obj.model_dump(mode="json"))
        return output

    def text_events(self, block, text, end=True):
        events = [
            ("TEXT_BLOCK_START", {"block_id": block}),
            ("TEXT_BLOCK_DELTA", {"block_id": block, "delta": text}),
        ]
        if end:
            events.append(("TEXT_BLOCK_END", {"block_id": block}))
        return events

    def final_text(self, output):
        return "".join(
            part.get("text", "")
            for msg in output[-1]["output"]
            if msg["type"] == "message"
            for part in msg["content"]
        )

    async def test_visible_answer_survives_thinking_before_text_end(self):
        for prefix in ("", "Earlier paragraph. "):
            with self.subTest(prefix=prefix):
                events = self.text_events("prior", prefix)
                events += self.text_events("answer", "Visible answer.", end=False)
                events += [
                    ("THINKING_BLOCK_START", {"block_id": "thought"}),
                    ("TEXT_BLOCK_END", {"block_id": "answer"}),
                    ("THINKING_BLOCK_DELTA", {"block_id": "thought", "delta": "internal"}),
                    ("THINKING_BLOCK_END", {"block_id": "thought"}),
                ]
                output = await self.replay(events)
                self.assertTrue(any(e.get("text") == "Visible answer." for e in output))
                self.assertEqual(self.final_text(output), prefix + "Visible answer.")

    async def test_thinking_delta_without_start_preserves_text(self):
        events = self.text_events("prior", "")
        events += self.text_events("answer", "Answer", end=False)
        events += [
            ("THINKING_BLOCK_DELTA", {"block_id": "thought", "delta": "internal"}),
            ("TEXT_BLOCK_END", {"block_id": "answer"}),
            ("THINKING_BLOCK_END", {"block_id": "thought"}),
        ]
        self.assertEqual(self.final_text(await self.replay(events)), "Answer")

    async def test_finalization_preserves_partial_text_after_completed_block(self):
        events = self.text_events("prior", "First. ")
        events += self.text_events("partial", "Second.", end=False)
        self.assertEqual(self.final_text(await self.replay(events)), "First. Second.")

    async def test_rotation_without_completed_block_preserves_message_order(self):
        events = self.text_events("answer", "Answer", end=False)
        events += [
            ("THINKING_BLOCK_START", {"block_id": "thought"}),
            ("TEXT_BLOCK_END", {"block_id": "answer"}),
            ("THINKING_BLOCK_DELTA", {"block_id": "thought", "delta": "internal"}),
            ("THINKING_BLOCK_END", {"block_id": "thought"}),
        ]
        output = await self.replay(events)
        self.assertEqual(self.final_text(output), "Answer")
        self.assertEqual([m["type"] for m in output[-1]["output"]], ["message", "reasoning"])

    async def test_completed_text_is_not_duplicated(self):
        events = self.text_events("answer", "Answer")
        events += [("THINKING_BLOCK_START", {"block_id": "thought"}),
                   ("THINKING_BLOCK_END", {"block_id": "thought"})]
        self.assertEqual(self.final_text(await self.replay(events)), "Answer")

    async def test_empty_reply_does_not_gain_invented_text(self):
        self.assertEqual(self.final_text(await self.replay(self.text_events("empty", ""))), "")


if __name__ == "__main__":
    unittest.main()
