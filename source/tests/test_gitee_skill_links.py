import base64
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import httpx

from qwenpaw.agents.skill_system import hub
from qwenpaw.agents.skill_system.workspace_service import SkillService
import qwenpaw.constant

COMMIT = "a" * 40
SKILL_MD = "---\nname: gitee-demo\ndescription: A test skill for repository import.\n---\n\n# Demo\n"
FILES = {
    "SKILL.md": SKILL_MD,
    "scripts/calculate.py": "print(2 + 3)\n",
    "references/guide.md": "# Guide\nUse the calculator.\n",
}
API = "/api/v5/repos/acme/finance-skills"


class GiteeSkillLinksTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="gitee-link-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        working = patch.object(qwenpaw.constant, "WORKING_DIR", self.root / "working")
        working.start()
        self.addCleanup(working.stop)
        self.overrides = {}
        self.files = dict(FILES)
        self.skill_root = "skills/demo"
        self.selected_ref = "main"
        client = httpx.AsyncClient(transport=httpx.MockTransport(self.respond))
        self.addAsyncCleanup(client.aclose)
        transport = patch.object(hub, "_async_client", client)
        transport.start()
        self.addCleanup(transport.stop)

    def respond(self, request):
        path = request.url.path
        if path in self.overrides:
            return self.overrides[path]
        if path == API:
            return httpx.Response(200, json={"default_branch": "main"})
        if path == API + "/commits/" + self.selected_ref:
            return httpx.Response(200, json={"sha": COMMIT})
        prefix = API + "/contents" + ("/" + self.skill_root if self.skill_root else "")
        if path.startswith(prefix):
            assert request.url.params.get("ref") == COMMIT
            relative = path[len(prefix):].strip("/")
            if relative in self.files:
                value = self.files[relative]
                data = value if isinstance(value, bytes) else value.encode()
                return httpx.Response(200, json={
                    "type": "file", "path": (self.skill_root + "/" if self.skill_root else "") + relative,
                    "encoding": "base64", "size": len(data),
                    "content": base64.b64encode(data).decode(),
                    "download_url": "https://gitee.com/login",
                })
            children = {}
            for name in self.files:
                if relative and not name.startswith(relative + "/"):
                    continue
                rest = name[len(relative) + 1:] if relative else name
                first, _, tail = rest.partition("/")
                child = relative + "/" + first if relative else first
                children[first] = {
                    "type": "dir" if tail else "file",
                    "name": first, "path": (self.skill_root + "/" if self.skill_root else "") + child,
                }
            if children:
                return httpx.Response(200, json=list(children.values()))
        return httpx.Response(404, json={"message": "not found"})

    async def test_gitee_directory_installs_complete_skill_through_existing_entry(self):
        workspace = self.root / "workspace"
        result = await hub.install_skill_from_hub(
            workspace_dir=workspace,
            bundle_url="https://gitee.com/acme/finance-skills/tree/main/skills/demo",
        )
        self.assertEqual(result.installed_from, "gitee")
        self.assertEqual(result.name, "demo")
        service = SkillService(workspace)
        self.assertIn("demo", [s.name for s in service.list_all_skills()])
        self.assertEqual(service.load_skill_file("demo", "scripts/calculate.py"), "print(2 + 3)\n")
        self.assertEqual(service.load_skill_file("demo", "references/guide.md"), "# Guide\nUse the calculator.\n")

    async def test_skill_md_links_raw_links_and_encoded_branch(self):
        urls = [
            "https://gitee.com/acme/finance-skills/blob/main/skills/demo/SKILL.md",
            "https://gitee.com/acme/finance-skills/raw/main/skills/demo/SKILL.md",
            "https://www.gitee.com/acme/finance-skills/tree/main/skills/demo?from=project#readme",
        ]
        for index, url in enumerate(urls):
            with self.subTest(url=url):
                result = await hub.install_skill_from_hub(
                    workspace_dir=self.root / str(index), bundle_url=url,
                )
                self.assertEqual(result.installed_from, "gitee")
                self.assertIn(COMMIT, result.source_url)
        self.selected_ref = "release/september"
        result = await hub.install_skill_from_hub(
            workspace_dir=self.root / "encoded",
            bundle_url="https://gitee.com/acme/finance-skills/tree/release%2Fseptember/skills/demo",
        )
        self.assertEqual(result.name, "demo")

    async def test_repository_root_uses_its_actual_default_branch(self):
        self.skill_root = ""
        self.selected_ref = "stable"
        self.overrides[API] = httpx.Response(200, json={"default_branch": "stable"})
        result = await hub.install_skill_from_hub(
            workspace_dir=self.root / "workspace",
            bundle_url="https://gitee.com/acme/finance-skills.git/",
        )
        self.assertEqual(result.name, "finance-skills")
        self.assertEqual(result.installed_from, "gitee")

    async def test_same_link_can_be_imported_into_existing_pool(self):
        from qwenpaw.agents.skill_system.pool_service import SkillPoolService
        result = await hub.import_pool_skill_from_hub(
            bundle_url="https://gitee.com/acme/finance-skills/tree/main/skills/demo",
        )
        self.assertEqual(result.installed_from, "gitee")
        self.assertIn("demo", [s.name for s in SkillPoolService().list_all_skills()])

    async def test_duplicate_requires_existing_rename_flow_and_keeps_original(self):
        from qwenpaw.exceptions import SkillConflictError
        url = "https://gitee.com/acme/finance-skills/tree/main/skills/demo"
        workspace = self.root / "workspace"
        await hub.install_skill_from_hub(workspace_dir=workspace, bundle_url=url)
        with self.assertRaises(SkillConflictError):
            await hub.install_skill_from_hub(workspace_dir=workspace, bundle_url=url)
        renamed = await hub.install_skill_from_hub(
            workspace_dir=workspace, bundle_url=url, target_name="demo-copy",
        )
        self.assertEqual(renamed.name, "demo-copy")
        self.assertEqual(SkillService(workspace).load_skill_file("demo", "scripts/calculate.py"), "print(2 + 3)\n")

    async def test_missing_skill_md_does_not_create_partial_installation(self):
        from qwenpaw.exceptions import SkillsError
        self.overrides[API + "/contents/skills/demo"] = httpx.Response(
            200, json=[{"type": "file", "path": "skills/demo/README.md"}],
        )
        workspace = self.root / "workspace"
        with self.assertRaisesRegex(SkillsError, "no SKILL.md"):
            await hub.install_skill_from_hub(
                workspace_dir=workspace,
                bundle_url="https://gitee.com/acme/finance-skills/tree/main/skills/demo",
            )
        self.assertEqual(SkillService(workspace).list_all_skills(), [])

    async def test_denied_repository_has_actionable_error(self):
        from qwenpaw.exceptions import SkillsError
        self.overrides[API + "/commits/main"] = httpx.Response(403)
        with self.assertRaisesRegex(SkillsError, "publicly accessible"):
            await hub.install_skill_from_hub(
                workspace_dir=self.root / "workspace",
                bundle_url="https://gitee.com/acme/finance-skills/tree/main/skills/demo",
            )


    async def test_compressed_gitee_access_error_is_reported_without_double_decode(self):
        import gzip
        from qwenpaw.exceptions import SkillsError
        self.overrides[API + "/commits/main"] = httpx.Response(
            403, headers={"Content-Encoding": "gzip"},
            stream=httpx.ByteStream(gzip.compress(b"Forbidden")),
        )
        workspace = self.root / "workspace"
        with self.assertRaisesRegex(SkillsError, "publicly accessible"):
            await hub.install_skill_from_hub(
                workspace_dir=workspace,
                bundle_url="https://gitee.com/acme/finance-skills/tree/main/skills/demo",
            )
        self.assertEqual(SkillService(workspace).list_all_skills(), [])

    async def test_compressed_github_rate_limit_keeps_existing_archive_fallback(self):
        import gzip
        import io
        import zipfile
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w") as archive:
            for name, value in FILES.items():
                archive.writestr("finance-skills-main/skills/demo/" + name, value)
        def respond(request):
            if request.url.host == "codeload.github.com":
                return httpx.Response(200, content=output.getvalue())
            return httpx.Response(
                403, headers={"Content-Encoding": "gzip"},
                stream=httpx.ByteStream(gzip.compress(
                    b'{"message":"API rate limit exceeded"}',
                )),
            )
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            with patch.object(hub, "_async_client", client):
                workspace = self.root / "workspace"
                result = await hub.install_skill_from_hub(
                    workspace_dir=workspace,
                    bundle_url="https://github.com/acme/finance-skills/tree/main/skills/demo",
                )
        self.assertEqual(result.installed_from, "github")
        self.assertEqual(
            SkillService(workspace).load_skill_file("demo", "scripts/calculate.py"),
            FILES["scripts/calculate.py"],
        )


    def limited_git_repository(self, *, ref="main", extra=None):
        import gzip
        import subprocess
        repository = self.root / "upstream"
        repository.mkdir()
        def git(*arguments):
            return subprocess.run(
                ["git", "-C", str(repository), *arguments],
                capture_output=True, check=True,
            ).stdout
        git("init", "--quiet", "--initial-branch=main")
        skill = repository / "skills/demo"
        for name, value in {**FILES, **(extra or {})}.items():
            target = skill / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(value if isinstance(value, bytes) else value.encode())
        (repository / "other-skill.txt").write_text("Must not be imported")
        git("add", ".")
        git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
            "commit", "--quiet", "-m", "fixture")
        git("branch", "release/september")
        commit = git("rev-parse", "HEAD").decode().strip()
        self.overrides[API + "/commits/" + ref] = httpx.Response(
            403, headers={"Content-Encoding": "gzip"},
            stream=httpx.ByteStream(gzip.compress(
                b"403 Forbidden (Rate Limit Exceeded)",
            )),
        )
        original = subprocess.Popen
        self.git_calls = []
        def redirect(arguments, *args, **kwargs):
            self.git_calls.append(list(arguments))
            redirected = [
                str(repository) if arg == "https://gitee.com/acme/finance-skills.git" else arg
                for arg in arguments
            ]
            if str(repository) in redirected:
                redirected[1:1] = ["-c", "protocol.file.allow=always"]
            return original(redirected, *args, **kwargs)
        patched = patch.object(subprocess, "Popen", side_effect=redirect)
        patched.start()
        self.addCleanup(patched.stop)
        return commit, repository, git

    async def test_gitee_rate_limit_falls_back_to_complete_git_skill(self):
        binary = b"\x00\xff\x80PNG"
        commit, _, _ = self.limited_git_repository(extra={
            "references/??.bin": binary,
            ".gitattributes": "references/??.bin export-ignore\n",
        })
        workspace = self.root / "workspace"
        result = await hub.install_skill_from_hub(
            workspace_dir=workspace,
            bundle_url="https://gitee.com/acme/finance-skills/tree/main/skills/demo",
        )
        self.assertEqual(result.installed_from, "gitee")
        self.assertIn(commit, result.source_url)
        skill = workspace / "skills/demo"
        self.assertEqual((skill / "references/??.bin").read_bytes(), binary)
        self.assertEqual((skill / "scripts/calculate.py").read_text(), FILES["scripts/calculate.py"])
        self.assertFalse((skill / "other-skill.txt").exists())
        self.assertFalse(any((workspace / "skills").rglob(".git")))

    async def test_gitee_rate_limit_git_fallback_supports_encoded_branch(self):
        commit, _, _ = self.limited_git_repository(ref="release/september")
        result = await hub.install_skill_from_hub(
            workspace_dir=self.root / "workspace",
            bundle_url="https://gitee.com/acme/finance-skills/tree/release%2Fseptember/skills/demo",
        )
        self.assertIn(commit, result.source_url)

    async def test_gitee_rate_limit_git_fallback_rejects_symlink_without_partial_install(self):
        from qwenpaw.exceptions import SkillsError
        _, repository, git = self.limited_git_repository()
        (repository / "skills/demo/outside-link").symlink_to("../../other-skill.txt")
        git("add", ".")
        git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
            "commit", "--quiet", "-m", "symlink fixture")
        workspace = self.root / "workspace"
        with self.assertRaisesRegex(SkillsError, "symlink|unsupported"):
            await hub.install_skill_from_hub(
                workspace_dir=workspace,
                bundle_url="https://gitee.com/acme/finance-skills/tree/main/skills/demo",
            )
        self.assertEqual(SkillService(workspace).list_all_skills(), [])

    async def test_gitee_rate_limit_git_download_remains_cancellable(self):
        from qwenpaw.exceptions import SkillImportCancelled
        self.limited_git_repository()
        workspace = self.root / "workspace"
        with self.assertRaises(SkillImportCancelled):
            await hub.install_skill_from_hub(
                workspace_dir=workspace,
                bundle_url="https://gitee.com/acme/finance-skills/tree/main/skills/demo",
                cancel_checker=lambda: any("fetch" in call for call in self.git_calls),
            )
        self.assertEqual(SkillService(workspace).list_all_skills(), [])


    async def test_gitee_rate_limit_root_uses_remote_head_without_guessing_main(self):
        import gzip
        _, repository, git = self.limited_git_repository()
        (repository / "SKILL.md").write_text(SKILL_MD)
        git("add", ".")
        git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
            "commit", "--quiet", "-m", "root skill")
        git("branch", "-m", "stable")
        self.overrides[API] = httpx.Response(
            403, headers={"Content-Encoding": "gzip"},
            stream=httpx.ByteStream(gzip.compress(b"Rate Limit Exceeded")),
        )
        result = await hub.install_skill_from_hub(
            workspace_dir=self.root / "workspace",
            bundle_url="https://gitee.com/acme/finance-skills",
        )
        self.assertEqual(result.name, "finance-skills")
        self.assertIn(git("rev-parse", "HEAD").decode().strip(), result.source_url)

    async def test_gitee_git_fallback_checks_skill_file_count_before_installing(self):
        from qwenpaw.exceptions import SkillsError
        self.limited_git_repository()
        workspace = self.root / "workspace"
        with patch.object(hub, "SKILL_PACKAGE_MAX_ENTRIES", 2):
            with self.assertRaisesRegex(SkillsError, "too many files"):
                await hub.install_skill_from_hub(
                    workspace_dir=workspace,
                    bundle_url="https://gitee.com/acme/finance-skills/tree/main/skills/demo",
                )
        self.assertEqual(SkillService(workspace).list_all_skills(), [])

    async def test_gitee_git_fallback_checks_total_skill_bytes_before_installing(self):
        from qwenpaw.exceptions import SkillsError
        self.limited_git_repository(extra={"references/large.bin": b"\0" * 80000})
        workspace = self.root / "workspace"
        with patch.object(hub, "SKILL_PACKAGE_MAX_BYTES", 64000):
            with self.assertRaisesRegex(SkillsError, "too large"):
                await hub.install_skill_from_hub(
                    workspace_dir=workspace,
                    bundle_url="https://gitee.com/acme/finance-skills/tree/main/skills/demo",
                )
        self.assertEqual(SkillService(workspace).list_all_skills(), [])

    async def test_gitee_git_fallback_does_not_guess_another_branch(self):
        from qwenpaw.exceptions import SkillsError
        self.limited_git_repository(ref="missing")
        workspace = self.root / "workspace"
        with self.assertRaisesRegex(SkillsError, "selected branch"):
            await hub.install_skill_from_hub(
                workspace_dir=workspace,
                bundle_url="https://gitee.com/acme/finance-skills/tree/missing/skills/demo",
            )
        self.assertEqual(SkillService(workspace).list_all_skills(), [])

    async def test_gitee_missing_repository_does_not_use_git_fallback(self):
        from qwenpaw.exceptions import SkillsError
        self.overrides[API + "/commits/main"] = httpx.Response(404)
        with patch("subprocess.Popen", side_effect=AssertionError("Git must not run")):
            with self.assertRaisesRegex(SkillsError, "not found"):
                await hub.install_skill_from_hub(
                    workspace_dir=self.root / "workspace",
                    bundle_url="https://gitee.com/acme/finance-skills/tree/main/skills/demo",
                )

    async def test_unsupported_or_escaping_files_are_rejected_without_installation(self):
        from qwenpaw.exceptions import SkillsError
        for entry in [
            {"type": "file", "path": "skills/demo/../../outside.md"},
            {"type": "file", "path": "skills/other/outside.md"},
            {"type": "symlink", "path": "skills/demo/link"},
        ]:
            with self.subTest(entry=entry):
                self.overrides[API + "/contents/skills/demo"] = httpx.Response(200, json=[
                    {"type": "file", "path": "skills/demo/SKILL.md"}, entry,
                ])
                workspace = self.root / str(len(str(entry)))
                with self.assertRaises(SkillsError):
                    await hub.install_skill_from_hub(
                        workspace_dir=workspace,
                        bundle_url="https://gitee.com/acme/finance-skills/tree/main/skills/demo",
                    )
                self.assertEqual(SkillService(workspace).list_all_skills(), [])

    async def test_binary_companion_files_keep_exact_bytes(self):
        companions = {
            "assets/logo.png": b"\x89PNG\r\n\x1a\n\xff",
            "references/template.xlsx": b"PK\x03\x04\xff\x00",
            "scripts/helper.bin": b"\xff\x00\x01",
        }
        self.files.update(companions)
        workspace = self.root / "workspace"
        result = await hub.install_skill_from_hub(
            workspace_dir=workspace,
            bundle_url="https://gitee.com/acme/finance-skills/tree/main/skills/demo",
        )
        self.assertEqual(result.installed_from, "gitee")
        for name, expected in companions.items():
            self.assertEqual(
                (workspace / "skills" / "demo" / name).read_bytes(), expected,
            )

    async def test_existing_direct_bundle_url_still_installs(self):
        url = "https://example.test/bundle.json"
        client = httpx.AsyncClient(transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json={"name": "direct-demo", "files": FILES}),
        ))
        async with client:
            with patch.object(hub, "_async_client", client):
                result = await hub.install_skill_from_hub(
                    workspace_dir=self.root / "workspace", bundle_url=url,
                )
        self.assertEqual(result.name, "direct-demo")
        self.assertEqual(result.installed_from, "url")

    async def test_existing_zip_upload_still_installs(self):
        import io
        import zipfile
        from qwenpaw.agents.skill_system.pool_service import SkillPoolService
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w") as archive:
            for name, content in FILES.items():
                archive.writestr(name, content)
        service = SkillPoolService()
        service.import_from_zip(data=output.getvalue(), target_name="zip-demo")
        self.assertIn("zip-demo", [s.name for s in service.list_all_skills()])

    async def test_existing_github_directory_link_still_installs(self):
        def github_response(request):
            path = request.url.path
            if request.url.host == "raw.githubusercontent.com":
                name = path.split("/skills/demo/", 1)[-1]
                return httpx.Response(200, text=FILES[name])
            if path == "/repos/acme/finance-skills":
                return httpx.Response(200, json={"default_branch": "main"})
            if "/contents/skills/demo" in path:
                rel = path.split("/contents/skills/demo", 1)[-1].strip("/")
                if rel in FILES:
                    return httpx.Response(200, json={
                        "type": "file", "path": "skills/demo/" + rel,
                        "content": base64.b64encode(FILES[rel].encode()).decode(),
                    })
                children = {}
                for name in FILES:
                    if rel and not name.startswith(rel + "/"):
                        continue
                    rest = name[len(rel) + 1:] if rel else name
                    first, _, tail = rest.partition("/")
                    child = rel + "/" + first if rel else first
                    children[first] = {
                        "type": "dir" if tail else "file", "path": "skills/demo/" + child,
                        "download_url": "https://raw.githubusercontent.com/acme/finance-skills/main/skills/demo/" + child,
                    }
                return httpx.Response(200, json=list(children.values()))
            return httpx.Response(404)
        client = httpx.AsyncClient(transport=httpx.MockTransport(github_response))
        async with client:
            with patch.object(hub, "_async_client", client):
                result = await hub.install_skill_from_hub(
                    workspace_dir=self.root / "workspace",
                    bundle_url="https://github.com/acme/finance-skills/tree/main/skills/demo",
                )
        self.assertEqual(result.installed_from, "github")
        self.assertEqual(result.name, "demo")
        self.assertEqual(SkillService(self.root / "workspace").load_skill_file("demo", "scripts/calculate.py"), "print(2 + 3)\n")
