import asyncio
import threading
import unittest
from collections import defaultdict
from types import SimpleNamespace
from unittest.mock import AsyncMock

from qwenpaw.hub.resource_routes import ResourceController
from qwenpaw.hub.service import RuntimeService
from qwenpaw.hub.models import RuntimeState
from qwenpaw.hub.resource_assignments import AssignmentError


class ConcurrencyTests(unittest.IsolatedAsyncioTestCase):
    async def test_stream_close_error_and_cancellation_release_request(self):
        for error in (RuntimeError("close failed"), asyncio.CancelledError()):
            controller = ResourceController.__new__(ResourceController)
            controller.inflight = defaultdict(int, employee=1)
            user = SimpleNamespace(user_id="employee", is_admin=False)
            upstream = SimpleNamespace(aclose=AsyncMock(side_effect=error))
            client = SimpleNamespace(aclose=AsyncMock())
            with self.assertRaises(type(error)):
                await controller.close_response(user, upstream, client)
            client.aclose.assert_awaited_once()
            self.assertEqual(controller.inflight["employee"], 0)

    async def test_projection_and_startup_use_same_runtime_lock(self):
        lock = threading.RLock()
        record = SimpleNamespace(runtime_id="user", state=RuntimeState.STOPPED)
        service = RuntimeService.__new__(RuntimeService)
        service._runtime_lock = lambda _: lock
        service.get = lambda _: record
        entered, release, startup = threading.Event(), threading.Event(), threading.Event()
        def projection(_):
            entered.set()
            self.assertTrue(release.wait(2))
        def start():
            with lock:
                startup.set()
                record.state = RuntimeState.RUNNING
        first = asyncio.create_task(asyncio.to_thread(service.synchronize_stopped_runtime, "user", projection))
        self.assertTrue(await asyncio.to_thread(entered.wait, 2))
        second = asyncio.create_task(asyncio.to_thread(start))
        await asyncio.sleep(.05)
        self.assertFalse(startup.is_set())
        release.set()
        await asyncio.gather(first, second)
        controller = ResourceController.__new__(ResourceController)
        controller.service = service
        controller.store = SimpleNamespace(needs_projection=lambda *a: True, project=lambda *a: self.fail("must not edit running config"))
        with self.assertRaises(AssignmentError):
            controller.project_stopped(record, {}, {})

if __name__ == "__main__":
    unittest.main()
