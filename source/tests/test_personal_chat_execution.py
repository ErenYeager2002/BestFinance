import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile
from unittest.mock import patch

from qwenpaw.hub.local_provisioner import LocalProcessRuntimeProvisioner
from qwenpaw.hub.models import RuntimeRecord, RuntimeState


class PersonalPythonEnvironmentTest(unittest.TestCase):
    def test_installed_dependency_survives_new_process_and_is_user_private(
        self,
    ):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)

            def environment(name):
                base = root / name
                record = RuntimeRecord(
                    runtime_id=name,
                    tenant_id=name,
                    owner_user_id=name,
                    provisioner="local",
                    host="127.0.0.1",
                    port=12345,
                    state=RuntimeState.CREATED,
                    working_dir=base / "working",
                    secret_dir=base / "secrets",
                    backup_dir=base / "backups",
                    log_file=base / "logs/app.log",
                )
                record.working_dir.mkdir(parents=True, exist_ok=True)
                with patch.dict(os.environ, {"PATH": os.defpath}, clear=True):
                    return LocalProcessRuntimeProvisioner.runtime_environment(
                        record,
                        {"PIP_TARGET": "/untrusted-shared-location"},
                    )

            first = environment("alice")
            packages = Path(first["PIP_TARGET"])
            self.assertTrue(packages.is_relative_to(root / "alice"))
            wheel = root / "personal_dependency-0.0.1-py3-none-any.whl"
            with zipfile.ZipFile(wheel, "w") as archive:
                archive.writestr("personal_dependency.py", "VALUE = 37")
                archive.writestr(
                    "personal_dependency-0.0.1.dist-info/METADATA",
                    "Metadata-Version: 2.1\nName: personal-dependency\nVersion: 0.0.1\n",
                )
                archive.writestr(
                    "personal_dependency-0.0.1.dist-info/WHEEL",
                    "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
                )
                archive.writestr(
                    "personal_dependency-0.0.1.dist-info/RECORD", ""
                )
            installed = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "pip",
                    "install",
                    "--no-index",
                    "--no-deps",
                    "--disable-pip-version-check",
                    str(wheel),
                ],
                env=first,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(installed.returncode, 0, installed.stderr)
            program = (
                "import personal_dependency;print(personal_dependency.VALUE)"
            )
            for _ in range(2):
                resumed = environment("alice")
                result = subprocess.run(
                    [sys.executable, "-c", program],
                    env=resumed,
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.strip(), "37")
            other = environment("bob")
            result = subprocess.run(
                [sys.executable, "-c", program],
                env=other,
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertNotEqual(first["PIP_TARGET"], other["PIP_TARGET"])


from agentscope.message import ToolResultState
from qwenpaw.agents.tools.shell import execute_shell_command


class ShellExecutionTest(unittest.IsolatedAsyncioTestCase):
    async def test_failed_process_is_reported_as_error_with_real_exit_code(
        self,
    ):
        with tempfile.TemporaryDirectory() as directory:
            result = await execute_shell_command(
                "printf 'failure evidence' >&2; exit 7",
                cwd=Path(directory),
            )
        self.assertEqual(result.state, ToolResultState.ERROR)
        self.assertEqual(result.metadata["exit_code"], 7)
        self.assertIn("failure evidence", result.content[0].text)


import asyncio
import shlex
from types import SimpleNamespace
from qwenpaw.tool_calls import ToolCoordinator


class ShellPipelineTest(unittest.IsolatedAsyncioTestCase):
    async def test_pipeline_does_not_hide_failed_python_with_default_shell(
        self,
    ):
        command = (
            shlex.quote(sys.executable)
            + " -c 'import sys;sys.exit(23)' 2>&1 | tail -10"
        )
        with tempfile.TemporaryDirectory() as directory:
            with patch.dict(os.environ, {"SHELL": ""}):
                result = await execute_shell_command(
                    command, cwd=Path(directory)
                )
        self.assertEqual(result.state, ToolResultState.ERROR)
        self.assertEqual(result.metadata["exit_code"], 23)


class ShellProgressTest(unittest.IsolatedAsyncioTestCase):
    async def test_progress_arrives_before_process_finishes(self):
        coordinator = ToolCoordinator()
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / "finished"
            program = "import time;from pathlib import Path;print('phase one',flush=True);time.sleep(1.5);Path('finished').write_text('yes');print('phase two')"
            command = (
                shlex.quote(sys.executable) + " -c " + shlex.quote(program)
            )

            async def handler(tool_call):
                yield await execute_shell_command(command, cwd=Path(directory))

            observed = False
            async for item in coordinator.execute(
                SimpleNamespace(
                    id="progress-test", name="execute_shell_command"
                ),
                handler,
                session_id="test",
                agent_id="test",
                root_session_id="test",
            ):
                if getattr(item, "state", None) == ToolResultState.RUNNING:
                    text = "".join(block.text for block in item.content)
                    if "phase one" in text:
                        self.assertFalse(marker.exists())
                        observed = True
            self.assertTrue(
                observed, "No output was visible before completion"
            )
            self.assertEqual(item.state, ToolResultState.SUCCESS)
            self.assertEqual(item.metadata["exit_code"], 0)
            self.assertIn("phase two", item.content[0].text)


class ShellCredentialTest(unittest.IsolatedAsyncioTestCase):
    async def test_injected_password_is_available_without_disclosing_in_output(
        self,
    ):
        secret = "fake-test-secret-49271"
        with tempfile.TemporaryDirectory() as directory:
            with patch.dict(os.environ, {"ZHIYUN_PASS": secret}):
                result = await execute_shell_command(
                    "printf '%s' \"$ZHIYUN_PASS\"",
                    cwd=Path(directory),
                )
        self.assertEqual(result.state, ToolResultState.SUCCESS)
        self.assertNotIn(secret, result.content[0].text)
        self.assertIn("[REDACTED]", result.content[0].text)


from qwenpaw.tool_calls import CancelReason


class ShellLifecycleTest(unittest.IsolatedAsyncioTestCase):
    async def test_timeout_is_failure_and_terminates_process(self):
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / "late-write"
            command = (
                shlex.quote(sys.executable)
                + " -c "
                + shlex.quote(
                    "import time;from pathlib import Path;time.sleep(2);Path('late-write').touch()"
                )
            )
            result = await execute_shell_command(
                command, timeout=0.15, cwd=Path(directory)
            )
            self.assertEqual(result.state, ToolResultState.ERROR)
            self.assertEqual(result.metadata["exit_code"], -1)
            await asyncio.sleep(0.2)
            self.assertFalse(marker.exists())

    async def test_user_cancel_still_interrupts_live_command(self):
        coordinator = ToolCoordinator()
        with tempfile.TemporaryDirectory() as directory:
            command = (
                shlex.quote(sys.executable)
                + " -c "
                + shlex.quote(
                    "import time;print('ready to cancel',flush=True);time.sleep(20)"
                )
            )

            async def handler(tool_call):
                yield await execute_shell_command(
                    command, timeout=30, cwd=Path(directory)
                )

            cancelled = False
            async for item in coordinator.execute(
                SimpleNamespace(
                    id="cancel-test", name="execute_shell_command"
                ),
                handler,
                session_id="test",
                agent_id="test",
                root_session_id="test",
            ):
                if (
                    getattr(item, "state", None) == ToolResultState.RUNNING
                    and not cancelled
                ):
                    self.assertTrue(
                        await coordinator.cancel(
                            "cancel-test", reason=CancelReason.USER
                        )
                    )
                    cancelled = True
            self.assertTrue(cancelled)
            self.assertEqual(item.state, ToolResultState.INTERRUPTED)

    async def test_background_command_runs_once_and_preserves_final_exit(self):
        coordinator = ToolCoordinator(
            default_timeout_secs=0.8, offload_on_deadline=True
        )
        completed = asyncio.Event()
        coordinator.on_completion(lambda entry: notify(completed))
        with tempfile.TemporaryDirectory() as directory:
            command = (
                shlex.quote(sys.executable)
                + " -c "
                + shlex.quote(
                    "import time;from pathlib import Path;print('starting',flush=True);time.sleep(1.2);Path('count').open('a').write('1');print('done')"
                )
            )

            async def handler(tool_call):
                yield await execute_shell_command(
                    command, timeout=5, cwd=Path(directory)
                )

            async for item in coordinator.execute(
                SimpleNamespace(
                    id="offload-test", name="execute_shell_command"
                ),
                handler,
                session_id="test",
                agent_id="test",
                root_session_id="test",
            ):
                pass
            self.assertTrue(item.metadata.get("offloaded"))
            await asyncio.wait_for(completed.wait(), timeout=8)
            entry = coordinator.get("offload-test")
            self.assertEqual(entry.final_response.metadata["exit_code"], 0)
            self.assertEqual(Path(directory, "count").read_text(), "1")


async def notify(event):
    event.set()


class StreamingSecretTest(unittest.IsolatedAsyncioTestCase):
    async def test_password_prefix_is_not_leaked_when_output_arrives_in_pieces(
        self,
    ):
        secret = "fake-test-secret-49271"
        coordinator = ToolCoordinator()
        with tempfile.TemporaryDirectory() as directory:
            program = "import os,time;value=os.environ['ZHIYUN_PASS'];print(value[:10],end='',flush=True);time.sleep(0.8);print(value[10:],flush=True);time.sleep(0.8)"
            command = (
                shlex.quote(sys.executable) + " -c " + shlex.quote(program)
            )

            async def handler(tool_call):
                yield await execute_shell_command(command, cwd=Path(directory))

            chunks = []
            with patch.dict(os.environ, {"ZHIYUN_PASS": secret}):
                async for item in coordinator.execute(
                    SimpleNamespace(
                        id="secret-stream", name="execute_shell_command"
                    ),
                    handler,
                    session_id="test",
                    agent_id="test",
                    root_session_id="test",
                ):
                    chunks.extend(block.text for block in item.content)
            self.assertNotIn(secret[:10], "".join(chunks))
            self.assertNotIn(secret, "".join(chunks))


from qwenpaw.hub.credentials import TenantCredentialVault
from qwenpaw.app.chats.utils import build_env_context


class PersonalCredentialIsolationTest(unittest.TestCase):
    def test_vault_projects_credentials_only_to_selected_personal_runtime(
        self,
    ):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            vault = TenantCredentialVault(
                root / "control.db", root / "vault-key"
            )
            vault.put(
                tenant_id="alice",
                scope="runtime:alice-runtime",
                name="ZHIYUN_PASS",
                value="fake-private-alice-password",
            )
            self.assertEqual(
                vault.resolve_environment(
                    tenant_id="alice",
                    runtime_id="alice-runtime",
                )["ZHIYUN_PASS"],
                "fake-private-alice-password",
            )
            self.assertNotIn(
                "ZHIYUN_PASS",
                vault.resolve_environment(
                    tenant_id="bob",
                    runtime_id="bob-runtime",
                ),
            )
            self.assertNotIn(
                "ZHIYUN_PASS",
                vault.resolve_environment(
                    tenant_id="alice",
                    runtime_id="another-runtime",
                ),
            )
            self.assertNotIn(
                "fake-private-alice-password",
                json.dumps(
                    vault.list_metadata(tenant_id="alice"),
                ),
            )

    def test_agent_receives_runtime_locations_and_credential_presence_only(
        self,
    ):
        with patch.dict(
            os.environ,
            {
                "PIP_TARGET": "/alice/persistent-packages",
                "PLAYWRIGHT_BROWSERS_PATH": "/shared/browsers",
                "ZHIYUN_USER": "fake-private-user",
                "ZHIYUN_PASS": "fake-private-password",
            },
        ):
            text = build_env_context()
        self.assertIn("/alice/persistent-packages", text)
        self.assertIn("/shared/browsers", text)
        self.assertIn("credentials are injected", text)
        self.assertNotIn("fake-private-user", text)
        self.assertNotIn("fake-private-password", text)


from qwenpaw.app.channels.renderer import MessageRenderer
from qwenpaw.schemas import ContentType, DataContent, MessageType


class ToolStatusRenderingTest(unittest.TestCase):
    def test_failed_interrupted_and_running_results_do_not_show_success_tick(
        self,
    ):
        renderer = MessageRenderer()
        for state in ("error", "interrupted", "denied", "running"):
            for output in ("evidence", '[{"type":"text","text":"evidence"}]'):
                with self.subTest(state=state, output=output):
                    message = SimpleNamespace(
                        type=MessageType.PLUGIN_CALL_OUTPUT,
                        content=[
                            DataContent(
                                type=ContentType.DATA,
                                data={
                                    "name": "execute_shell_command",
                                    "state": state,
                                    "output": output,
                                },
                            )
                        ],
                    )
                    text = "".join(
                        part.text
                        for part in renderer.message_to_parts(message)
                    )
                    self.assertNotIn("✅", text)
                    self.assertIn("evidence", text)


class LiteralCredentialCommandTest(unittest.IsolatedAsyncioTestCase):
    async def test_plaintext_secret_command_is_rejected_before_execution(self):
        secret = "fake-test-secret-49271"
        with tempfile.TemporaryDirectory() as directory:
            with patch.dict(os.environ, {"ZHIYUN_PASS": secret}):
                result = await execute_shell_command(
                    "printf '" + secret + "'; touch executed", cwd=Path(directory),
                )
            self.assertEqual(result.state, ToolResultState.ERROR)
            self.assertFalse(Path(directory, "executed").exists())
            self.assertNotIn(secret, result.content[0].text)


if __name__ == "__main__":
    unittest.main()
