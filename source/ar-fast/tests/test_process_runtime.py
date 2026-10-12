"""Native HTTP + real one-shot Worker, with private synthetic data and no network.

Run with the native Linux environment. Nothing uses the live service database,
Hub credentials, financial workbooks or Zhiyun. Worker children have a separate
network namespace; an unlisted test URL also rejects fetching before login.
"""
import hashlib
import io
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from uuid import uuid4

import httpx
import jwt
from openpyxl import Workbook


SERVICE = Path(__file__).resolve().parents[1]
CORE = Path(os.environ.get("BESTFINANCE_TEST_CORE", SERVICE / "vendor/financial-core"))
KEY = b"process-test-only-identity-key-at-least-32-bytes"


class ProcessRuntimeTests(unittest.TestCase):
    def test_31_dates_survive_api_restart_and_worker_failure_without_replay(self):
        self.assertEqual(sys.platform, "linux", "Run in the isolated Linux test environment")
        with tempfile.TemporaryDirectory(prefix="native-process-", dir=SERVICE.parents[1] / ".deployment/finance-migration") as temporary:
            root = Path(temporary)
            (root / "identity.key").write_bytes(KEY)
            env = {name: value for name, value in os.environ.items()
                   if not name.startswith(("FINANCIAL_", "BESTFINANCE_AR_"))}
            env.update({
                "PYTHONPATH": str(SERVICE / "src"),
                "BESTFINANCE_AR_CORE_ROOT": str(CORE),
                "BESTFINANCE_AR_DATA_DIR": str(root / "data"),
                "BESTFINANCE_AR_KEY_FILE": str(root / "identity.key"),
                "FINANCIAL_DATA_DIR": str(root / "data"),
                "FINANCIAL_DATABASE_URL": f"sqlite:///{root / 'data/finance.db'}",
                "FINANCIAL_PROJECT_ROOT": str(CORE),
                "FINANCIAL_SKILL_DIR": str(CORE / "skills"),
                "FINANCIAL_EXTERNAL_SKILL_DIR": "",
                "FINANCIAL_ENV": "test",
                "FINANCIAL_NETWORK_POLICY_MODE": "internal",
                "FINANCIAL_ZHIYUN_BASE_URL": "http://127.0.0.1:1",
                "PYTHONDONTWRITEBYTECODE": "1",
            })
            with (root / "children.log").open("w+") as log:
                subprocess.run([sys.executable, "-m", "bestfinance_ar.bootstrap", "--expected-revision", "none"],
                               env=env, stdout=log, stderr=log, check=True, timeout=40)
                with socket.socket() as listener:
                    listener.bind(("127.0.0.1", 0))
                    port = listener.getsockname()[1]
                process = None

                def start_api():
                    child = subprocess.Popen([sys.executable, "-m", "uvicorn", "bestfinance_ar.app:create_app",
                        "--factory", "--host", "127.0.0.1", "--port", str(port)], env=env, stdout=log, stderr=log)
                    deadline = time.monotonic() + 35
                    while time.monotonic() < deadline:
                        if child.poll() is not None:
                            break
                        try:
                            if httpx.get(f"http://127.0.0.1:{port}/healthz", timeout=1, trust_env=False).status_code == 200:
                                return child
                        except httpx.HTTPError:
                            pass
                        time.sleep(.2)
                    child.terminate()
                    child.wait(timeout=10)
                    raise AssertionError("Private test API did not become ready")

                def stop_api():
                    if process is not None and process.poll() is None:
                        process.terminate()
                        try:
                            process.wait(timeout=15)
                        except subprocess.TimeoutExpired:
                            process.kill()
                            process.wait(timeout=10)

                def call(method, path, **kwargs):
                    now = int(time.time())
                    subject = kwargs.pop("subject", "process-admin")
                    token = jwt.encode({"iss": "bestfinance-hub", "aud": "bestfinance-ar-fast",
                        "sub": subject, "username": subject, "role": "admin", "iat": now, "exp": now + 30},
                        KEY, algorithm="HS256")
                    return httpx.request(method, f"http://127.0.0.1:{port}/api/ar-fast" + path,
                        headers={"Authorization": "Bearer " + token}, timeout=30, trust_env=False, **kwargs)

                def upload(role, name):
                    book = Workbook()
                    book.active.append(["合成测试材料"])
                    book.active.append(["不含真实业务数据"])
                    stream = io.BytesIO()
                    book.save(stream)
                    book.close()
                    data = stream.getvalue()
                    response = call("POST", "/uploads", data={"role": role}, files={
                        "upload": (name, data, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
                    self.assertEqual(response.status_code, 200, response.text)
                    return response.json()["id"], hashlib.sha256(data).hexdigest()

                def run_worker():
                    # Fails closed if a network namespace cannot be created.
                    subprocess.run(["unshare", "--net", sys.executable, "-m", "bestfinance_ar.worker",
                        "--pools", "workflow", "--worker-id", "isolated-process-test", "--once"],
                        env=env, stdout=log, stderr=log, check=True, timeout=45)

                try:
                    process = start_api()
                    config = call("PUT", "/configuration", json={"account": "synthetic-account", "password": "synthetic-password"})
                    self.assertEqual(config.status_code, 200, config.text)
                    ledger, ledger_hash = upload("profit_loss_ledgers", "2026年盈亏核算表.xlsx")
                    flow, flow_hash = upload("receipt_flow_table", "2026年到账流转表.xlsx")
                    originals = {ledger: ledger_hash, flow: flow_hash}
                    materials = call("GET", "/materials").json()
                    dates = [f"2026-08-{day:02d}" for day in range(1, 32)]
                    body = {"request_id": str(uuid4()), "reconciliation_dates": dates[::-1],
                        "expected_material_set_id": materials.get("material_set_id"),
                        "files": {"profit_loss_ledgers": [ledger], "receipt_flow_table": [flow]}}
                    submitted = call("POST", "/batches", json=body)
                    self.assertEqual(submitted.status_code, 200, submitted.text)
                    batch = submitted.json()
                    batch_id = batch["id"]
                    self.assertEqual(batch["reconciliation_dates"], dates)
                    self.assertEqual(len(batch["workflows"]), 31)
                    published_materials = call("GET", "/materials").json()

                    # API process is gone. The separate Worker still prepares the
                    # first day's immutable working copies from the durable queue.
                    stop_api()
                    run_worker()
                    process = start_api()
                    restored = call("GET", f"/batches/{batch_id}").json()
                    self.assertEqual(restored["workflows"][0]["stage"], "fetching_data", restored)
                    self.assertTrue(all(day["state"] == "queued" for day in restored["workflows"][1:]))
                    resolved = call("GET", f"/submissions/{body['request_id']}")
                    self.assertEqual(resolved.status_code, 200, resolved.text)
                    self.assertEqual(resolved.json()["batch"]["id"], batch_id)
                    self.assertEqual(call("POST", "/batches", json=body).json()["id"], batch_id)
                    self.assertEqual(len(call("GET", "/batches").json()), 1)
                    self.assertEqual(call("GET", f"/batches/{batch_id}", subject="other-admin").status_code, 404)

                    # Deterministic configuration failure before external login.
                    run_worker()
                    failed = call("GET", f"/batches/{batch_id}").json()
                    self.assertEqual(failed["state"], "failed", failed)
                    self.assertEqual(failed["workflows"][0]["state"], "failed", failed)
                    self.assertTrue(all(day["state"] != "succeeded" for day in failed["workflows"][1:]))
                    self.assertEqual(call("GET", "/materials").json(), published_materials)
                    for file_id, digest in originals.items():
                        files = [path for folder in (root / "data").rglob(file_id)
                                 for path in folder.rglob("*") if path.is_file()]
                        self.assertTrue(files, "Uploaded source was removed after failed fetch")
                        self.assertTrue(any(path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == digest for path in files))
                    run_worker()
                    after_idle = call("GET", f"/batches/{batch_id}").json()
                    self.assertEqual(after_idle["workflows"][0]["state"], "failed")
                    self.assertEqual(len(after_idle["workflows"][0]["actions"]), len(failed["workflows"][0]["actions"]))
                    self.assertEqual(len(call("GET", "/batches").json()), 1)
                    print(json.dumps({"dates": 31, "api_restart_submission_recovered": True,
                        "worker_ran_without_api": True, "failure_did_not_replay": True,
                        "original_materials_preserved": True, "real_financial_run": False}))
                except Exception:
                    log.flush()
                    log.seek(0)
                    # The private log contains synthetic data only, never live secrets.
                    print(log.read()[-10000:], file=sys.stderr)
                    raise
                finally:
                    stop_api()


if __name__ == "__main__":
    unittest.main()
