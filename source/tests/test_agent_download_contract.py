import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import quote, unquote

from fastapi import FastAPI
from fastapi.testclient import TestClient
from qwenpaw.app.routers import files


class AgentDownloadContractTests(unittest.TestCase):
    def test_download_bytes_name_and_workspace_access(self):
        with tempfile.TemporaryDirectory() as temporary, tempfile.TemporaryDirectory() as outside:
            root = Path(temporary)
            workspace = root / "workspaces/default"
            workspace.mkdir(parents=True)
            target = workspace / "表格-codex测试.csv"
            contents = "销售,金额\n测试,100\n".encode("utf-8-sig")
            target.write_bytes(contents)
            external = Path(outside) / "other.csv"
            external.write_bytes(contents)
            (workspace / "escape.csv").symlink_to(external)
            private = workspace / "agent.json"
            private.write_text("{}")
            app = FastAPI()
            app.include_router(files.router)
            with patch.object(files, "_ALLOWED_ROOT", root), patch.dict("os.environ", {"QWENPAW_HUB_MANAGED": "1"}), TestClient(app) as client:
                response = client.get("/files/preview/" + quote(str(target), safe="/"))
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.content, contents)
                self.assertIn(target.name, unquote(response.headers["content-disposition"]))
                for denied in [external, workspace / "escape.csv", private]:
                    with self.subTest(path=denied):
                        self.assertEqual(client.get("/files/preview/" + quote(str(denied), safe="/")).status_code, 403)
                self.assertEqual(client.get("/files/preview/" + str(workspace / "missing.csv")).status_code, 404)
