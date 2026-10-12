# Repository import contracts use real isolated Git fixtures and no public network.
from __future__ import annotations

import base64
from pathlib import Path
import subprocess
import tempfile
import unittest

from qwenpaw.hub.repository_skills import RepositorySkillImporter, run_git


class LocalRepositoryRunner:
    def __init__(self, repository):
        self.repository = repository
        self.arguments = []
        self.environments = []

    def __call__(self, arguments, *, cwd=None, environment=None):
        self.arguments.append(arguments)
        self.environments.append(environment)
        redirected = [str(self.repository) if arg.startswith(("https://gitee.com/", "https://github.com/")) else arg for arg in arguments]
        return run_git(redirected, cwd=cwd, environment=environment)


class RepositoryImportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.repo = self.root / "upstream"
        self.repo.mkdir()
        self.git("init", "--initial-branch=main")
        skill = self.repo / "skills/invoice-report"
        (skill / "references").mkdir(parents=True)
        (skill / "scripts").mkdir()
        (skill / "SKILL.md").write_text(
            "---\nname: invoice-report\ndescription: Summarize invoices\n---\nRead invoices.\n",
        )
        (skill / "references/sample.bin").write_bytes(bytes([0, 255, 128, 65]))
        (skill / "scripts/run.sh").write_text("#!/bin/sh\nprintf 'report\n'\n")
        (skill / "scripts/run.sh").chmod(0o755)
        self.git("add", ".")
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", "fixture")
        self.git("branch", "release/2026")
        self.git("tag", "v1")
        self.runner = LocalRepositoryRunner(self.repo)

    def tearDown(self):
        self.temp.cleanup()

    def git(self, *arguments):
        return subprocess.run(
            ["git", "-C", str(self.repo), *arguments],
            capture_output=True, check=True,
        ).stdout

    def test_gitee_subdirectory_and_slash_branch_preserve_complete_skill(self):
        importer = RepositorySkillImporter(runner=self.runner)
        bundle = importer.fetch(
            "https://gitee.com/example/finance-skills/tree/release/2026/skills/invoice-report",
        )
        self.assertEqual(bundle.publication.name, "invoice-report")
        self.assertEqual(bundle.publication.content,
                         "---\nname: invoice-report\ndescription: Summarize invoices\n---\nRead invoices.\n")
        self.assertEqual(base64.b64decode(bundle.publication.binary_files["references/sample.bin"]),
                         bytes([0, 255, 128, 65]))
        self.assertIn("scripts/run.sh", bundle.publication.executable_files)
        self.assertEqual(bundle.source["provider"], "gitee")
        self.assertEqual(bundle.source["ref"], "release/2026")
        self.assertEqual(bundle.source["commit"], self.git("rev-parse", "HEAD").decode().strip())



    def test_github_tag_and_private_credentials_do_not_enter_arguments_or_metadata(self):
        import json
        importer = RepositorySkillImporter(runner=self.runner)
        token = "fixture-secret-token"
        bundle = importer.fetch("https://github.com/example/finance-skills", ref="v1",
                                subdir="skills/invoice-report", username="fixture-owner", token=token)
        self.assertEqual(bundle.source["ref"], "v1")
        self.assertEqual(bundle.source["provider"], "github")
        self.assertNotIn(token, json.dumps(bundle.source))
        self.assertNotIn(token, str(self.runner.arguments))
        self.assertTrue(any("Authorization: Basic " in str(env) for env in self.runner.environments))

    def test_unsafe_url_and_subdirectory_cannot_escape_repository(self):
        from qwenpaw.hub.repository_skills import RepositoryImportError
        importer = RepositorySkillImporter(runner=self.runner)
        for url in ["file:///tmp/repo", "https://user:secret@gitee.com/example/repo", "https://localhost/example/repo"]:
            with self.subTest(url=url), self.assertRaises(RepositoryImportError):
                importer.fetch(url)
        self.assertEqual(self.runner.arguments, [])
        with self.assertRaises(RepositoryImportError):
            importer.fetch("https://gitee.com/example/repo", subdir="../invoice-report")

    def test_export_ignore_cannot_silently_drop_a_required_file(self):
        from qwenpaw.hub.repository_skills import RepositoryImportError
        (self.repo / "skills/invoice-report/.gitattributes").write_text("references/sample.bin export-ignore\n")
        self.git("add", ".")
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", "export policy")
        importer = RepositorySkillImporter(runner=self.runner)
        with self.assertRaisesRegex(RepositoryImportError, "complete"):
            importer.fetch("https://gitee.com/example/repo", subdir="skills/invoice-report")


if __name__ == "__main__":
    unittest.main()
