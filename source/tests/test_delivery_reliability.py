"""Use only temporary tenant data and an in-process ASGI server."""
import hashlib
import io
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from zipfile import ZipFile

import httpx
from fastapi import FastAPI, Header, HTTPException

from qwenpaw.app.routers.console import _terminal_chat_result
from qwenpaw.hub.deliveries import install_delivery_routes


def workbook(value):
    stream = io.BytesIO()
    with ZipFile(stream, "w") as archive:
        archive.writestr("[Content_Types].xml", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
        archive.writestr("xl/workbook.xml", value)
    return stream.getvalue()


class DeliveryTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        app = FastAPI()
        self.app = app
        app.state.hub_config = NS(control_plane=NS(proxy=NS(max_request_size_bytes=16384)))
        users = {u:NS(user_id=u, disabled=False) for u in ["a", "b"]}
        def user(authorization: str = Header(default="")):
            if authorization not in users:
                raise HTTPException(401)
            return users[authorization]
        service = NS(root_dir=self.root, get=lambda runtime_id: NS(tenant_id="account",owner_user_id=runtime_id))
        vault = NS(get_runtime_secret=lambda **kw: "unit-" + kw["runtime_id"])
        deletion = NS(begin_request=lambda _: None, end_request=lambda _: None)
        install_delivery_routes(app, service, NS(get_user=users.get), vault, deletion, user)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
        self.addAsyncCleanup(self.client.aclose)

    async def publish(self, content, name, owner="a", credential=None):
        return await self.client.post("/internal/deliveries/" + owner, params={"name":name}, content=content,
                                      headers={"Authorization":"Bearer " + (credential or ("unit-"+owner))})

    async def test_overwrite_delete_and_cross_account(self):
        path = self.root / "报告.xlsx"
        versions = []
        for val in ("first","second"):
            data = workbook(f'<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><definedNames>{val}</definedNames></workbook>')
            path.write_bytes(data)
            resp = await self.publish(path.read_bytes(), path.name)
            self.assertEqual(resp.status_code,200)
            digest = resp.json()["sha256"]
            self.assertEqual(digest, hashlib.sha256(data).hexdigest())
            versions.append(("/api/files/preview/__bestfinance_delivered__/"+digest+"/"+path.name,data))
        path.unlink()
        for url, data in versions:
            self.assertEqual((await self.client.get(url,headers={"Authorization":"a"})).content,data)
            self.assertEqual((await self.client.get(url,headers={"Authorization":"b"})).status_code,404)
            self.assertEqual((await self.client.get(url)).status_code,401)

    async def test_runtime_publishes_and_validates_hub_receipt(self):
        from unittest.mock import patch
        import os
        from urllib.parse import unquote
        from qwenpaw.services.delivered_files import publish_delivery

        file = self.root / "有空格 的附件.txt"
        file.write_text("第一版", encoding="utf-8")
        Client = httpx.AsyncClient
        def connect(**kwargs):
            return Client(transport=httpx.ASGITransport(app=self.app), **kwargs)
        environment = {"QWENPAW_HUB_ENDPOINT":"http://127.0.0.1:18000",
                       "QWENPAW_HUB_RUNTIME_ID":"a","QWENPAW_RUNTIME_INTERNAL_TOKEN":"unit-a"}
        with patch.dict(os.environ,environment), patch("qwenpaw.services.delivered_files.httpx.AsyncClient",side_effect=connect):
            url = await publish_delivery(file)
        preview = "/api/files/preview/" + url.removeprefix("file:///")
        self.assertTrue(unquote(url).endswith(file.name))
        self.assertEqual((await self.client.get(preview, headers={"Authorization":"a"})).content,file.read_bytes())

    async def test_structure_limit_and_runtime_scope(self):
        for b in (b"", b"not a zip", workbook("<invalid"), workbook("<html/>")):
            self.assertEqual((await self.publish(b,"sample.xlsx")).status_code,422)
        self.assertEqual((await self.publish(b"x"*16385,"sample.txt")).status_code,413)
        self.assertEqual((await self.publish(b"file","sample.pdf")).status_code,422)
        self.assertEqual((await self.publish(b"x","x.txt",owner="b",credential="unit-a")).status_code,403)
        self.assertEqual((await self.publish(b"x","../test.txt")).status_code,400)

    def test_terminal_events(self):
        sid="chat"
        self.assertIsNone(_terminal_chat_result({"object":"message","status":"completed"},sid))
        self.assertIsNone(_terminal_chat_result({"type":"turn_usage"},sid))
        self.assertEqual(_terminal_chat_result({"type":"rate_limited","error":"quota"},sid)["error"]["code"],"rate_limited")
        self.assertEqual(_terminal_chat_result({"object":"response","status":"completed","output":[]},sid)["error"]["code"],"empty_response")
        self.assertEqual(_terminal_chat_result({"object":"response","status":"cancelled"},sid)["status"],"cancelled")
        for masked in ([{"type":"reasoning"}], [{"type":"message", "content":[]}], [{"type":"tool_call_output"}]):
            self.assertEqual(_terminal_chat_result({"object":"response","status":"completed","output":masked},sid)["status"],"failed")
        from qwenpaw.app.routers.console import _background_task_cancel_error
        self.assertEqual(_background_task_cancel_error(timed_out=False,timeout_seconds=10)["code"],"cancelled")
        self.assertEqual(_background_task_cancel_error(timed_out=True,timeout_seconds=10)["code"],"timeout")

        out = [{"type":"message","content":[{"type":"text","text":"done"}]}]
        result = _terminal_chat_result({"object":"response","status":"completed","output":out},sid)
        self.assertEqual((result["status"],result["output"]),("completed",out))


if __name__ == "__main__":
    unittest.main()
