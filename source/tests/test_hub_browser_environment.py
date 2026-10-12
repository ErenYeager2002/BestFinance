import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from qwenpaw.hub.local_provisioner import LocalProcessRuntimeProvisioner
from qwenpaw.hub.models import RuntimeRecord, RuntimeState


BROWSERS = "/home/lee/qwenpaw-isolated/.venv/share/playwright-browsers"


class PersonalBrowserEnvironmentTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(
            prefix="personal-browser-env-test-",
        )
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)

    def record(self, name):
        base = self.root / name
        record = RuntimeRecord(
            runtime_id=name, tenant_id=name, owner_user_id=name,
            provisioner="local", host="127.0.0.1", port=12345,
            state=RuntimeState.CREATED, working_dir=base / "working",
            secret_dir=base / "secrets", backup_dir=base / "backups",
            log_file=base / "logs/app.log",
        )
        (record.working_dir / "tmp").mkdir(parents=True)
        return record

    def test_personal_runtime_launches_existing_browser_without_redownload(self):
        program = (
            "import asyncio,json\n"
            "from playwright.async_api import async_playwright\n"
            "async def main():\n"
            " async with async_playwright() as p:\n"
            "  browser=await p.chromium.launch(headless=True)\n"
            "  try:\n"
            "   page=await browser.new_page()\n"
            "   await page.set_content('<title>Personal Browser</title>"
            "<button>ready</button>')\n"
            "   await page.locator('button').click()\n"
            "   print(json.dumps({'title':await page.title(),"
            "'button':await page.locator('button').text_content()}))\n"
            "  finally:await browser.close()\n"
            "asyncio.run(main())\n"
        )
        record = self.record("alice")
        with patch.dict(os.environ, {
            "PATH": os.path.dirname(sys.executable) + os.pathsep + "/usr/bin",
            "PLAYWRIGHT_BROWSERS_PATH": BROWSERS,
        }, clear=True):
            environment = LocalProcessRuntimeProvisioner.runtime_environment(
                record, {},
            )
        completed = subprocess.run(
            [sys.executable, "-c", program], env=environment,
            cwd=record.working_dir, capture_output=True, text=True,
            timeout=20,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(json.loads(completed.stdout), {
            "title": "Personal Browser", "button": "ready",
        })

    def test_shared_browser_does_not_share_user_homes_or_host_credentials(self):
        with patch.dict(os.environ, {
            "PLAYWRIGHT_BROWSERS_PATH": BROWSERS,
            "HOME": "/host-private-home",
            "HOST_API_TOKEN": "must-not-leak",
        }, clear=True):
            first = LocalProcessRuntimeProvisioner.runtime_environment(
                self.record("alice"),
                {"OPENAI_API_KEY": "alice-key",
                 "QWENPAW_RUNTIME_INTERNAL_TOKEN": "alice-boundary"},
            )
            second = LocalProcessRuntimeProvisioner.runtime_environment(
                self.record("bob"),
                {"OPENAI_API_KEY": "bob-key",
                 "QWENPAW_RUNTIME_INTERNAL_TOKEN": "bob-boundary"},
            )
        self.assertEqual(first["PLAYWRIGHT_BROWSERS_PATH"], BROWSERS)
        self.assertEqual(second["PLAYWRIGHT_BROWSERS_PATH"], BROWSERS)
        self.assertNotEqual(first["HOME"], second["HOME"])
        self.assertNotEqual(
            first["QWENPAW_SECRET_DIR"], second["QWENPAW_SECRET_DIR"],
        )
        self.assertEqual(first["OPENAI_API_KEY"], "alice-key")
        self.assertEqual(second["OPENAI_API_KEY"], "bob-key")
        self.assertEqual(
            first["QWENPAW_RUNTIME_INTERNAL_TOKEN"], "alice-boundary",
        )
        self.assertEqual(
            second["QWENPAW_RUNTIME_INTERNAL_TOKEN"], "bob-boundary",
        )
        self.assertNotIn("HOST_API_TOKEN", first)
        self.assertNotIn("HOST_API_TOKEN", second)

    def test_absent_host_browser_path_preserves_playwright_default(self):
        with patch.dict(os.environ, {}, clear=True):
            environment = LocalProcessRuntimeProvisioner.runtime_environment(
                self.record("alice"), {},
            )
        self.assertNotIn("PLAYWRIGHT_BROWSERS_PATH", environment)


if __name__ == "__main__":
    unittest.main()
