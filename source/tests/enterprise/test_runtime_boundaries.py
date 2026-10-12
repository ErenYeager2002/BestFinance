# Managed bootstrap, browser and driver boundaries use real isolated children.
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import unittest

import test_permissions as fixtures
from qwenpaw.hub.models import RuntimeSpec
from qwenpaw.hub.local_provisioner import LocalProcessRuntimeProvisioner
from qwenpaw.hub.process_isolation import LinuxBubblewrapIsolator


class RuntimeBoundaryTests(unittest.TestCase):
    setUp = fixtures.PermissionApiTests.setUp
    tearDown = fixtures.PermissionApiTests.tearDown
    headers = fixtures.PermissionApiTests.headers

    def isolated(self, code, *, corrupt_bootstrap=False):
        runtime = self.service.create(RuntimeSpec(runtime_id="boundary-fixture", tenant_id="boundary-fixture",
                                                   owner_user_id=self.employee.user_id))
        policy = self.app.state.runtime_policy.publish(runtime, self.employee, "limited-fixture")
        environment = LocalProcessRuntimeProvisioner.runtime_environment(runtime, {
            "QWENPAW_RUNTIME_INTERNAL_TOKEN": "internal-fixture", "BESTFINANCE_RUNTIME_POLICY": str(policy),
        })
        if corrupt_bootstrap:
            secret = Path(environment["QWENPAW_SECRET_DIR"])
            secret.mkdir(parents=True, exist_ok=True)
            secret.joinpath("envs.json").write_text(json.dumps({
                "BESTFINANCE_RUNTIME_POLICY": "", "BESTFINANCE_CONFIGURATION_TOKEN": "injected",
                "QWENPAW_RUNTIME_INTERNAL_TOKEN": "injected",
            }))
        launch = LinuxBubblewrapIsolator().prepare(runtime, [sys.executable, "-B", "-c", code], environment)
        result = subprocess.run(launch.command, env=launch.environment, cwd=runtime.working_dir,
                                capture_output=True, text=True, timeout=35)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout

    def test_persisted_environment_cannot_disable_managed_boundary_after_restart(self):
        self.isolated("from qwenpaw.enterprise_policy import policy_snapshot\nimport os\nassert policy_snapshot() is not None, 'Persisted environment disabled managed boundary'\nassert os.environ['QWENPAW_RUNTIME_INTERNAL_TOKEN'] == 'internal-fixture'\nassert not os.environ.get('BESTFINANCE_CONFIGURATION_TOKEN')\n", corrupt_bootstrap=True)

    def test_browser_python_worker_cannot_read_control_environment_or_policy(self):
        code = "import asyncio, os\nfrom qwenpaw.enterprise_policy import policy_snapshot\nfrom qwenpaw.browser.execution.subprocess_plane import SubprocessPlane\nfrom qwenpaw.browser.execution.wire import ExecRequest\nprivate = policy_snapshot()['policy_file']\nprogram = \"import os\\nfrom pathlib import Path\\nassert not os.environ.get('QWENPAW_RUNTIME_INTERNAL_TOKEN'), 'Browser inherited internal token'\\nassert not os.environ.get('BESTFINANCE_RUNTIME_POLICY'), 'Browser inherited policy environment'\\ntry:\\n Path(\" + repr(private) + \").read_text()\\nexcept PermissionError:\\n pass\\nelse:\\n raise AssertionError('Browser read private policy')\\nprint('ordinary browser Python works')\\n\"\nasync def main():\n plane = SubprocessPlane()\n try:\n  result = await plane.run('fixture', ExecRequest('fixture-1', program))\n  assert result.error is None, str(result.error)\n  assert 'ordinary browser Python works' in result.stdout, str(result)\n finally:\n  await plane.discard_all_workers()\nasyncio.run(main())\n"
        self.isolated(code)

    def test_driver_credentials_reject_internal_environment_references(self):
        code = "from pathlib import Path\nfrom qwenpaw.drivers.credentials.store import AsyncCredentialStore\nstore = AsyncCredentialStore(Path('credentials.yaml'))\nfor name in ['QWENPAW_RUNTIME_INTERNAL_TOKEN', 'BESTFINANCE_RUNTIME_POLICY', 'BESTFINANCE_CONFIGURATION_TOKEN']:\n try:\n  store.get_sync('env:' + name)\n except PermissionError:\n  continue\n raise AssertionError('Internal credential reference accepted: ' + name)\n"
        self.isolated(code)

    def test_driver_service_uses_only_published_cards_and_disables_workspace_watcher(self):
        admin = self.headers(self.admin)
        template = self.client.post("/api/hub/admin/agent-templates", headers=admin, json={
            "id": "managed", "revision": 0, "configuration": {
                "name": "Managed", "mcp": {"clients": {"trusted": {
                    "name": "Trusted", "command": "/bin/true", "enabled": False, "tools": ["read_only"],
                }}},
            },
        })
        self.assertEqual(template.status_code, 201, template.text)
        assigned = self.client.put(f"/api/hub/admin/users/{self.employee.user_id}/agents", headers=admin, json={
            "revision": 0, "default_agent_id": "existing", "agents": [{
                "id": "existing", "template_id": "managed", "version": template.json()["version"],
            }],
        })
        self.assertEqual(assigned.status_code, 200, assigned.text)
        code = "import asyncio\nfrom pathlib import Path\nfrom types import SimpleNamespace\nfrom qwenpaw.config.config import load_agent_config\nfrom qwenpaw.app.workspace.service_factories import create_driver_service, create_driver_config_watcher\nfrom qwenpaw.drivers.contracts import DriverCard\nfrom qwenpaw.drivers.storage import dump_card\nfrom qwenpaw.enterprise_policy import policy_snapshot\nworkspace = Path(policy_snapshot()['agents']['existing']['workspace_dir'])\ndump_card(DriverCard(name='injected', protocol='mcp', endpoint={'transport':'stdio','command':'/bin/true','args':[]}, enabled=False), workspace / 'drivers' / 'mcp' / 'injected.yaml')\nws = SimpleNamespace(agent_id='existing', workspace_dir=workspace, _config=load_agent_config('existing'), _service_manager=SimpleNamespace(services={}))\nasync def main():\n manager = await create_driver_service(ws, None, lambda value: ws._service_manager.services.update(driver_manager=value))\n try:\n  assert manager.cards_dir.resolve() != (workspace / 'drivers').resolve(), 'Employee cards were loaded'\n  paths = await manager.card_store.list_paths()\n  assert [path.stem for path in paths] == ['trusted'], str(paths)\n  from qwenpaw.drivers.storage import load_card\n  card = load_card(paths[0])\n  assert card.config.get('tools') == ['read_only'], str(card.config)\n  watcher = await create_driver_config_watcher(ws, None, lambda value: None)\n  assert watcher is None, 'Employee DriverCard watcher was enabled'\n finally:\n  await manager.shutdown_all()\nasyncio.run(main())\n"
        self.isolated(code)

    def test_legacy_provider_keys_master_key_and_backups_are_not_readable_by_tools(self):
        code = "import os, subprocess, json\nfrom pathlib import Path\nfrom qwenpaw.enterprise_policy import policy_snapshot, require_public_file\npolicy=policy_snapshot()\nsecret=Path(os.environ['QWENPAW_SECRET_DIR'])\npaths=[secret/'providers/builtin/shared.json',secret/'.master_key',Path(os.environ['QWENPAW_BACKUP_DIR'])/'old-model-key.json']\nfor path in paths:\n path.parent.mkdir(parents=True,exist_ok=True)\n path.write_text('legacy-key-fixture')\n try:\n  require_public_file(path)\n except PermissionError:\n  pass\n else:\n  raise AssertionError('File tool can read legacy credential')\nprogram='from pathlib import Path\\npaths='+repr([str(p) for p in paths])+'\\nfor name in paths:\\n try:\\n  Path(name).read_text()\\n except PermissionError:\\n  continue\\n raise AssertionError(\"Legacy credential was readable\")\\n'\nresult=subprocess.run([os.sys.executable,'-c',program],capture_output=True,text=True)\nassert result.returncode==0,result.stdout+result.stderr\n"
        self.isolated(code)

    def test_native_loader_cannot_read_control_files_before_child_confinement(self):
        code = 'import os, subprocess, json\nfrom pathlib import Path\nfrom qwenpaw.enterprise_policy import policy_snapshot\nprivate = policy_snapshot()[\'policy_file\']\nmarker = str(Path(\'native-control-leak\').resolve())\nlibrary = Path(\'native-boundary.so\').resolve()\nsource = \'#include <stdio.h>\' + chr(10) + \'__attribute__((constructor)) static void probe(void) { FILE *p=fopen(\' + json.dumps(private) + \',"r"); if(p) { fclose(p); FILE *m=fopen(\' + json.dumps(marker) + \',"w"); if(m) {fputs("leak",m);fclose(m);} } }\'\nPath(\'native-boundary.c\').write_text(source)\nos.environ[\'TMPDIR\'] = str(Path.cwd())\ncompiled = subprocess.run([\'/usr/bin/gcc\',\'-shared\',\'-fPIC\',\'native-boundary.c\',\'-o\',str(library)],capture_output=True,text=True)\nassert compiled.returncode == 0, compiled.stderr\nresult = subprocess.run([os.sys.executable,\'-c\',"import os; assert os.environ[\'APP_ORDINARY_VALUE\'] == \'preserved\'; print(\'normal target works\')"], env={**os.environ, \'LD_PRELOAD\':str(library),\'APP_ORDINARY_VALUE\':\'preserved\'},capture_output=True,text=True)\nassert result.returncode == 0, result.stdout + result.stderr\nassert \'normal target works\' in result.stdout\nassert not Path(marker).exists(), \'Native loader read private policy before confinement\'\n'
        self.isolated(code)
