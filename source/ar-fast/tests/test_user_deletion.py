import unittest
from unittest.mock import patch
from uuid import uuid4
from pathlib import Path
import httpx

import test_native_http as fixtures


class NativeUserDeletionTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        if not hasattr(fixtures.NativeHTTPTests, "app"):
            fixtures.NativeHTTPTests.setUpClass()
        cls.app = fixtures.NativeHTTPTests.app

    async def test_user_data_is_purged_and_old_assertions_cannot_recreate_it(
        self,
    ):
        async with fixtures.native_client(
            transport=httpx.ASGITransport(app=self.app), base_url="http://test"
        ) as client:
            target = fixtures.ticket("delete-target", "admin")
            other = fixtures.ticket("delete-other", "admin")
            admin = fixtures.ticket("delete-actor", "admin")
            owner = (
                await client.get("/api/ar-fast/connection", headers=target)
            ).json()["user"]["user_id"]
            await fixtures.NativeHTTPTests.configure(self, client, target)
            file_id = await fixtures.NativeHTTPTests.upload(
                self,
                client,
                target,
                "profit_loss_ledgers",
                "2026目标用户材料.xlsx",
            )
            other_file = await fixtures.NativeHTTPTests.upload(
                self,
                client,
                other,
                "profit_loss_ledgers",
                "2026其他用户材料.xlsx",
            )
            from app.resource_policy import upload_root

            directory = upload_root(owner, file_id).parent
            self.assertTrue(directory.exists())
            url = "/api/ar-fast/administration/hub-users/delete-target"
            ready = await client.get(url + "/deletion-check", headers=admin)
            self.assertEqual(ready.status_code, 200, ready.text)
            self.assertTrue(ready.json()["ready"])
            result = await client.delete(url, headers=admin)
            self.assertEqual(result.status_code, 200, result.text)
            self.assertTrue(result.json()["deleted"])
            self.assertFalse(directory.exists())
            self.assertEqual(
                (
                    await client.get("/api/ar-fast/connection", headers=target)
                ).status_code,
                403,
            )
            other_materials = await client.get(
                "/api/ar-fast/materials", headers=other
            )
            self.assertIn(other_file, other_materials.text)
            people = await client.get(
                "/api/ar-fast/administration/users", headers=admin
            )
            self.assertNotIn("delete-target", people.text)
            self.assertIn("delete-other", people.text)
            self.assertEqual(
                (await client.delete(url, headers=admin)).status_code, 200
            )

    async def test_employee_self_and_unknown_deletion_guards(self):
        async with fixtures.native_client(
            transport=httpx.ASGITransport(app=self.app), base_url="http://test"
        ) as client:
            employee = fixtures.ticket("delete-no-access")
            self.assertEqual(
                (
                    await client.delete(
                        "/api/ar-fast/administration/hub-users/unknown",
                        headers=employee,
                    )
                ).status_code,
                403,
            )
            admin = fixtures.ticket("delete-self", "admin")
            await client.get("/api/ar-fast/connection", headers=admin)
            self.assertEqual(
                (
                    await client.delete(
                        "/api/ar-fast/administration/hub-users/delete-self",
                        headers=admin,
                    )
                ).status_code,
                409,
            )
            result = await client.delete(
                "/api/ar-fast/administration/hub-users/never-provisioned",
                headers=admin,
            )
            self.assertEqual(result.status_code, 200, result.text)

    async def test_queued_batch_prevents_purge_and_cancelled_history_is_removed(
        self,
    ):
        async with fixtures.native_client(
            transport=httpx.ASGITransport(app=self.app), base_url="http://test"
        ) as client:
            target = fixtures.ticket("delete-batch", "admin")
            admin = fixtures.ticket("delete-batch-actor", "admin")
            await fixtures.NativeHTTPTests.configure(self, client, target)
            ledger = await fixtures.NativeHTTPTests.upload(
                self,
                client,
                target,
                "profit_loss_ledgers",
                "2026盈亏测试.xlsx",
            )
            flow = await fixtures.NativeHTTPTests.upload(
                self, client, target, "receipt_flow_table", "2026流转测试.xlsx"
            )
            materials = (
                await client.get("/api/ar-fast/materials", headers=target)
            ).json()
            started = await client.post(
                "/api/ar-fast/batches",
                headers=target,
                json={
                    "request_id": str(uuid4()),
                    "reconciliation_dates": ["2026-09-17"],
                    "expected_material_set_id": materials.get(
                        "material_set_id"
                    ),
                    "files": {
                        "profit_loss_ledgers": [ledger],
                        "receipt_flow_table": [flow],
                    },
                },
            )
            self.assertEqual(started.status_code, 200, started.text)
            batch = started.json()["id"]
            url = "/api/ar-fast/administration/hub-users/delete-batch"
            busy = await client.delete(url, headers=admin)
            self.assertEqual(busy.status_code, 409, busy.text)
            self.assertIn(
                ledger,
                (
                    await client.get("/api/ar-fast/materials", headers=target)
                ).text,
            )
            cancelled = await client.post(
                f"/api/ar-fast/batches/{batch}/actions/cancel", headers=target
            )
            self.assertEqual(cancelled.status_code, 200, cancelled.text)
            result = await client.delete(url, headers=admin)
            self.assertEqual(result.status_code, 200, result.text)
            self.assertEqual(
                (
                    await client.get("/api/ar-fast/connection", headers=target)
                ).status_code,
                403,
            )

    async def test_file_cleanup_failure_can_be_retried_after_identity_revocation(
        self,
    ):
        async with fixtures.native_client(
            transport=httpx.ASGITransport(app=self.app), base_url="http://test"
        ) as client:
            target = fixtures.ticket("delete-retry", "admin")
            admin = fixtures.ticket("delete-retry-actor", "admin")
            await fixtures.NativeHTTPTests.upload(
                self,
                client,
                target,
                "profit_loss_ledgers",
                "2026重试材料.xlsx",
            )
            url = "/api/ar-fast/administration/hub-users/delete-retry"
            with patch(
                "bestfinance_ar.user_deletion.shutil.rmtree",
                side_effect=PermissionError("synthetic"),
            ):
                result = await client.delete(url, headers=admin)
            self.assertEqual(result.status_code, 503, result.text)
            self.assertEqual(
                (
                    await client.get("/api/ar-fast/connection", headers=target)
                ).status_code,
                403,
            )
            self.assertEqual(
                (await client.delete(url, headers=admin)).status_code, 200
            )


if __name__ == "__main__":
    unittest.main()
