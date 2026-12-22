"""Voucher mount contracts. The optional Linux smoke test uses temporary data only."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from qwenpaw.hub.process_isolation import LinuxBubblewrapIsolator, ProcessIsolationError


PILOT = "bid-payment-kingdee-import"


class VoucherMountTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        rt = self.base / "runtimes" / "rt-test"
        self.working = rt / "working"
        self.workspace = self.working / "workspaces" / "agent"
        self.pilot = self.workspace / "skills" / PILOT
        self.pilot.mkdir(parents=True)
        self.pool = self.working / "skill_pool"
        self.shared = self.base / "shared_skill_pool"
        self.directories = (self.working, self.workspace.parent, self.workspace)
        self.record = SimpleNamespace(
            working_dir=self.working, secret_dir=rt / "secret", backup_dir=rt / "backup",
            log_file=rt / "logs" / "main.log", runtime_id="rt-test",
        )
        self.configure(self.workspace)

    def configure(self, workspace):
        profiles = {"agent": {"workspace_dir": str(workspace)}}
        (self.working / "config.json").write_text(json.dumps({"agents": {"profiles": profiles}}))

    def prepare(self, managed="0"):
        isolator = LinuxBubblewrapIsolator("bwrap")
        with patch.object(isolator, "_probe"), patch("qwenpaw.hub.process_isolation._read_roots", return_value=[]):
            args = isolator.prepare(self.record, ["chat"], {"QWENPAW_HUB_MANAGED": managed}).command
        return [(args[i], Path(args[i + 1])) for i in range(args.index("--"))
                if args[i] in ("--bind", "--ro-bind")]

    def link(self, path, target):
        try:
            path.symlink_to(target, target_is_directory=True)
        except OSError as exc:
            self.skipTest(f"symlinks unavailable: {exc}")

    def test_admin_standard_and_custom_paths(self):
        (self.pool / PILOT).mkdir(parents=True)
        other = self.working / "different" / "project"
        alternate = other / "skills" / PILOT
        alternate.mkdir(parents=True)
        self.configure(other)
        mounts = self.prepare()
        for package in (self.pilot, alternate, self.pool / PILOT):
            self.assertIn(("--ro-bind", package), mounts)
            self.assertNotIn(("--ro-bind", package.parent), mounts)
        for directory in (*self.directories, other):
            cache = directory / ".voucher-control"
            self.assertTrue(cache.is_dir())
            self.assertIn(("--ro-bind", cache), mounts)
        self.assertEqual(mounts, self.prepare())

    def test_managed_projection_keeps_existing_boundary(self):
        (self.working / ".hub-resources.json").write_text('{"agents":["agent"]}')
        for name in ("agent.json", "skill.json"):
            (self.workspace / name).write_text("{}")
        managed = self.prepare("1")
        for item in (self.workspace / "skills", self.workspace / "agent.json",
                     self.workspace / "skill.json", self.working / "config.json", self.pilot):
            self.assertIn(("--ro-bind", item), managed)
        for folder in self.directories:
            self.assertIn(("--ro-bind", folder / ".voucher-control"), managed)

    def test_shared_package_follows_pool_bind_and_managed_cannot_see_pool(self):
        (self.shared / PILOT).mkdir(parents=True)
        self.link(self.pool, self.shared)
        mounts = self.prepare()
        self.assertLess(mounts.index(("--bind", self.shared)), mounts.index(("--ro-bind", self.shared / PILOT)))
        (self.working / ".hub-resources.json").write_text('{"agents":["agent"]}')
        for name in ("agent.json", "skill.json"):
            (self.workspace / name).write_text("{}")
        managed = self.prepare("1")
        self.assertIn(("--ro-bind", self.workspace / "skills"), managed)
        self.assertFalse(any(p.is_relative_to(self.shared) for _, p in managed))

    def test_uninstalled_pilot_is_not_created(self):
        self.pilot.rmdir()
        mounts = self.prepare()
        self.assertFalse(self.pilot.exists())
        self.assertNotIn(("--ro-bind", self.pilot), mounts)

    def test_reject_outside_workspace_before_creating_ledger(self):
        other = self.base / "other"
        other.mkdir()
        self.configure(other)
        with self.assertRaises(ProcessIsolationError):
            self.prepare()
        self.assertEqual(list(other.iterdir()), [])

    def test_reject_symlinks_without_touching_target(self):
        other = self.base / "other"
        other.mkdir()
        self.pilot.rmdir()
        for target in (self.pilot, self.workspace / ".voucher-control", self.pool):
            self.link(target, other)
            with self.assertRaises(ProcessIsolationError):
                self.prepare()
            self.assertEqual(list(other.iterdir()), [])
            target.unlink()

    @unittest.skipUnless(
        sys.platform.startswith("linux") and shutil.which("bwrap") and os.getenv("BF_BWRAP_SMOKE") == "1",
        "opt-in temporary Linux bubblewrap smoke test",
    )
    def test_real_bwrap(self):
        (self.shared / PILOT).mkdir(parents=True)
        self.link(self.pool, self.shared)
        (self.working / ".hub-resources.json").write_text('{"agents":["agent"]}')
        for name in ("agent.json", "skill.json"):
            (self.workspace / name).write_text("{}")
        controls = [folder / ".voucher-control" for folder in self.directories]
        for managed in ("0", "1"):
            protected = [self.pilot, *controls]
            writable = [self.workspace]
            if managed == "0":
                protected.append(self.pool / PILOT)
                writable.extend([self.pool, self.pilot.parent])
            code = """
import errno, pathlib, sys
for name in sys.argv[1:]:
    writable, directory = name.split(":", 1)
    path = pathlib.Path(directory)
    assert path.is_dir(), directory
    try:
        (path / "mock.txt").write_text("ok")
    except OSError as exc:
        assert writable == "no" and exc.errno == errno.EROFS, (name, exc)
    else:
        assert writable == "yes", directory
"""
            command = [sys.executable, "-I", "-B", "-c", code,
                       *("no:" + str(p) for p in protected), *("yes:" + str(p) for p in writable)]
            launch = LinuxBubblewrapIsolator().prepare(
                self.record, command, {"QWENPAW_HUB_MANAGED": managed, "PATH": "/usr/bin:/bin"},
            )
            probe = subprocess.run(launch.command, env=launch.environment, cwd=self.working,
                                   capture_output=True, text=True, timeout=15, check=False)
            self.assertEqual(probe.returncode, 0, probe.stderr)
