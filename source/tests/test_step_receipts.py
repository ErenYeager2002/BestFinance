"""Run in a disposable workspace. No external service calls are made."""
import asyncio
import multiprocessing
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
import hashlib

from agentscope.tool import ToolResponse
from qwenpaw.runtime.step_receipts import StepReceipts, receipt_path


def journal(directory, prompt="生成样表"):
    return StepReceipts(receipt_path(directory, "test-user", "chat"), prompt, [], {})


def crash_after_receiving(directory):
    call = SimpleNamespace(id="one", name="write_file", input={"file_path": str(Path(directory)/"report.md"), "content":"已完成"})
    journal(directory).begin(call)
    Path(call.input["file_path"]).write_text(call.input["content"], encoding="utf-8")
    os._exit(70)


class TestStepReceipts(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    async def test_worker_dies_after_write_before_ack(self):
        process = multiprocessing.get_context("spawn").Process(target=crash_after_receiving, args=(self.root,))
        process.start()
        process.join(20)
        self.assertEqual(process.exitcode, 70)
        recovered = journal(self.root, "继续")
        self.assertIn("工具已完成", recovered.recover())
        async def must_not_run(call):
            self.fail("replayed a completed write")
            yield ToolResponse()
        call = SimpleNamespace(id="new-id", name="write_file", input={"file_path": str(self.root/"report.md"),"content":"已完成"})
        result = [r async for r in recovered.acting(call, must_not_run)]
        self.assertEqual(result[-1].state,"success")
        recovered.finish()
        self.assertFalse(journal(self.root, "继续").recover())

    async def test_unknown_external_payment_waits_for_evidence(self):
        calls=[]
        call=SimpleNamespace(id="a",name="post_payment",input={"document":"TEST-1"})
        # Downstream accepts it, network dies before an ack.
        async def calls_external(_):
            calls.append(1)
            raise ConnectionError()
            yield ToolResponse()
        first=journal(self.root)
        with self.assertRaises(ConnectionError):
            [r async for r in first.acting(call,calls_external)]
        second=journal(self.root,"继续")
        self.assertIn("结果待核对",second.recover())
        call.id="b"
        result=[r async for r in second.acting(call,calls_external)]
        self.assertEqual(result[0].state,"error")
        self.assertEqual(calls,[1])
        with second.transaction() as db:
            uid=db.execute("SELECT id FROM steps").fetchone()[0]
        another=SimpleNamespace(id="other",name="post_payment",input={"document":"TEST-2"})
        async def accepted(_):
            yield ToolResponse(metadata={"receipt_id":"TEST-2-OK"})
        self.assertEqual([r.state async for r in second.acting(another,accepted)],["success"])
        third=journal(self.root,"核实步骤 "+uid+" 已完成 测试下游回执 TX-1")
        self.assertIn("TX-1",third.recover())
        result=[r async for r in third.acting(call,calls_external)]
        self.assertEqual(result[-1].state,"success")
        call.input["memo"]="different wording"
        conflict=[r async for r in third.acting(call,calls_external)]
        self.assertEqual(conflict[-1].state,"error")
        self.assertEqual(conflict[-1].id,call.id)
        self.assertEqual(calls,[1])

    async def test_readonly_and_separate_input(self):
        first=journal(self.root)
        read=SimpleNamespace(id="r",name="read_file",input={})
        async def handler(_):
            yield ToolResponse()
        [r async for r in first.acting(read,handler)]
        self.assertFalse(first.db.exists())
        first.begin(SimpleNamespace(id="w",name="write_file",input={"file_path":str(self.root/"x"),"content":"y"}))
        self.assertFalse(journal(self.root,"另一个任务").recover())
        self.assertNotEqual(receipt_path(self.root,"test-user","chat"),receipt_path(self.root,"other","chat"))

    async def test_changed_explicit_attachment_does_not_resume_old_write(self):
        source = self.root/"source.xlsx"
        source.write_bytes(b"original-test-data")
        refs = [{"path":str(source),"sha256":hashlib.sha256(source.read_bytes()).hexdigest()}]
        first=StepReceipts(journal(self.root).db,"input",refs,{"name":"test-skill","revision":"1"})
        first.begin(SimpleNamespace(id="a",name="post_payment",input={"document":"TEST-1"}))
        source.write_bytes(b"replacement")
        recover=journal(self.root,"继续")
        self.assertIn("已更换",recover.recover())
        self.assertEqual(recover.begin(SimpleNamespace(id="b",name="post_payment",input={}))[1].state,"error")

    async def test_normal_sdk_dispatch_uses_receipts(self):
        from qwenpaw.agents.react_agent import QwenPawAgent
        calls=[]
        class Toolkit:
            async def call_tool(self, tool_call, state):
                calls.append(tool_call.name)
                yield ToolResponse()
        agent=object.__new__(QwenPawAgent)
        agent.toolkit=Toolkit()
        agent.state=SimpleNamespace()
        agent._step_receipts=journal(self.root)
        call=SimpleNamespace(id="a",name="post_payment",input={"document":"TEST-1"})
        [r async for r in agent._acting_impl(call)]
        agent._step_receipts=journal(self.root,"继续")
        self.assertIn("工具已完成",agent._step_receipts.recover())
        call.id="b"
        [r async for r in agent._acting_impl(call)]
        self.assertEqual(calls,["post_payment"])


if __name__ == "__main__":
    unittest.main()
