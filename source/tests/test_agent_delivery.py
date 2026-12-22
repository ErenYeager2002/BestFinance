"""Validate artifacts at the existing send-file tool boundary."""
import asyncio
import tempfile
import unittest
import zipfile
from unittest.mock import patch
from qwenpaw.app.routers import files
from pathlib import Path

from agentscope.message import ToolResultState
from qwenpaw.agents.tools.send_file import send_file_to_user


class ArtifactDeliveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def send(self, path):
        return asyncio.run(send_file_to_user(str(path)))

    def test_missing_and_empty_files_do_not_claim_success_or_emit_download(self):
        empty = self.root / 'empty.csv'
        empty.touch()
        for path in (self.root / 'missing.xlsx', empty, self.root):
            with self.subTest(path=path.name):
                result = self.send(path)
                self.assertEqual(result.state, ToolResultState.ERROR)
                self.assertFalse(any(block.type == 'data' for block in result.content))

    def test_invalid_workbook_is_not_delivered_as_excel(self):
        path = self.root / 'wrong.xlsx'
        path.write_text('<html>upstream error</html>')
        result = self.send(path)
        self.assertEqual(result.state, ToolResultState.ERROR)
        self.assertFalse(any(block.type == 'data' for block in result.content))

    def test_real_workbook_keeps_name_and_download_payload(self):
        path = self.root / 'codex测试.xlsx'
        path.write_bytes((Path(__file__).parent / 'fixtures/agent_delivery_valid.xlsx').read_bytes())
        result = self.send(path)
        self.assertEqual(result.state, ToolResultState.SUCCESS)
        attachments = [block for block in result.content if block.type == 'data']
        self.assertEqual(len(attachments), 1)
        self.assertEqual(attachments[0].name, 'codex测试.xlsx')

    def test_hub_denied_file_never_emits_download(self):
        workspace = self.root / "workspaces/default"
        workspace.mkdir(parents=True)
        denied = workspace / "agent.json"
        denied.write_text("{}")
        with patch.object(files, "_ALLOWED_ROOT", self.root), patch.dict("os.environ", {"QWENPAW_HUB_RUNTIME_ID": "test", "QWENPAW_HUB_MANAGED": "1"}):
            result = self.send(denied)
        self.assertEqual(result.state, ToolResultState.ERROR)
        self.assertFalse(any(block.type == "data" for block in result.content))

    def test_corrupt_zip_payload_is_rejected(self):
        path = self.root / "broken.zip"
        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_STORED) as archive:
            archive.writestr("result.csv", b"original-payload")
        path.write_bytes(path.read_bytes().replace(b"original-payload", b"modified-payload"))
        result = self.send(path)
        self.assertEqual(result.state, ToolResultState.ERROR)

    def test_oversized_office_xml_is_rejected(self):
        path = self.root / "oversized.xlsx"
        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("[Content_Types].xml", "<Types/>")
            archive.writestr("xl/workbook.xml", "<workbook>" + " " * (16 * 1024 * 1024) + "</workbook>")
        self.assertEqual(self.send(path).state, ToolResultState.ERROR)


if __name__ == '__main__':
    unittest.main()
