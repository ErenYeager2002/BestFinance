import asyncio
import json
from types import SimpleNamespace as S
from unittest.mock import patch
import unittest
import tempfile
from pathlib import Path
from qwenpaw.providers.response_stream import CompleteResponseStream
from qwenpaw.app.chats.query_error_dump import write_query_error_dump

class Response:
    async def __aenter__(self): return self
    async def __aexit__(self, *args): pass
    def __aiter__(self): return self.events()
    async def events(self):
        yield S(type="response.incomplete", response=S(id="resp_test", model="gpt-6.1-sol", status="incomplete", max_output_tokens=16384, incomplete_details=S(reason="max_output_tokens"), usage=S(input_tokens=500, output_tokens=16384, total_tokens=16884, output_tokens_details=S(reasoning_tokens=16000)), output=[{"secret": "DO_NOT_SAVE"}]))

def check_incomplete(tmp_path):
    async def run():
        async with CompleteResponseStream(Response()) as stream:
            async for _ in stream: pass
    try:
        asyncio.run(run())
    except RuntimeError as error:
        exc = error
    else:
        raise AssertionError("Incomplete response must fail")
    assert "单次输出额度" in str(exc)
    assert exc.response_diagnostics["reasoning_tokens"] == 16000
    assert exc.response_diagnostics["max_output_tokens"] == 16384
    assert exc.response_diagnostics["response_id"] == "resp_test"
    assert "DO_NOT_SAVE" not in json.dumps(exc.response_diagnostics)
    with patch("tempfile.gettempdir", return_value=str(tmp_path)):
        result = write_query_error_dump(None, exc, {})
    payload = json.loads(__import__("pathlib").Path(result).read_text())
    assert payload["response_diagnostics"] == exc.response_diagnostics

class DiagnosticsTests(unittest.TestCase):
    def test_incomplete(self):
        with tempfile.TemporaryDirectory() as folder:
            check_incomplete(Path(folder))
if __name__ == "__main__": unittest.main()
