"""Behavior tests for the shared finance configuration boundary."""
import base64
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from qwenpaw.hub.credentials import TenantCredentialVault
from qwenpaw.hub.finance_config import FinanceConfigStore


class FinanceConfigTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.vault = TenantCredentialVault(self.root / 'control.db', self.root / 'key')
        self.store = FinanceConfigStore(self.root, self.vault)
        self.skill = 'receivable-writeoff-daily'
        self.pool = self.root / 'shared_skill_pool'
        (self.pool / self.skill / 'config').mkdir(parents=True)
        (self.pool / self.skill / 'config' / 'rules.json').write_text('{"a":1}')
        (self.pool / 'skill.json').write_text(json.dumps({'skills': {self.skill: {'display_name': '核销'}}}))

    def runtime(self, name='one', skills=None):
        home = self.root / name
        ws = home / 'workspaces' / 'default'
        ws.mkdir(parents=True)
        (home / 'config.json').write_text(json.dumps({'agents': {'profiles': {'default': {'workspace_dir': str(ws)}}}}))
        names = [self.skill] if skills is None else skills
        (ws / 'skill.json').write_text(json.dumps({'skills': {s: {'enabled': True} for s in names}}))
        for s in names:
            (ws / 'skills' / s / 'config').mkdir(parents=True)
        return SimpleNamespace(working_dir=home, owner_user_id=name, runtime_id=name, provisioner='local-process')

    def connect(self):
        return self.store.save_connection('zhiyun', {'username': 'demo', 'password': 'secret-demo', 'base': 'https://demo.invalid', 'app_id': 'test-id'}, True, self.store.read()['revision'])

    def test_ciphertext_at_rest_and_no_secret_in_overview(self):
        self.connect()
        self.assertNotIn(b'secret-demo', (self.root / 'control.db').read_bytes())
        overview = self.store.overview()
        self.assertNotIn('secret-demo', json.dumps(overview))
        self.assertIn('password', overview['connections'][0]['configured_fields'])

    def test_projection_aliases_authorization_and_separate_session_paths(self):
        self.connect()
        a, b, denied = self.runtime(), self.runtime('two'), self.runtime('denied', [])
        ea, eb, ed = (self.store.project(r) for r in (a,b,denied))
        self.assertEqual(ea['ZHIYUN_PASS'], 'secret-demo')
        self.assertEqual(ea['ZHIYUN_PASSWORD'], 'secret-demo')
        config=json.loads(Path(ea['ZHIYUN_LOCAL_JSON']).read_text())
        for field in ('username','password','base_url','app_id'):
            self.assertTrue(config.get(field), f'Spot-check login requires {field}')
        self.assertNotEqual(ea['ZHIYUN_LOCAL_JSON'], eb['ZHIYUN_LOCAL_JSON'])
        self.assertNotIn('ZHIYUN_PASS', ed)
        self.assertFalse((denied.working_dir / '.config/finance/zhiyun.local.json').exists())
        # A user editing their own local skill manifest cannot obtain a new
        # system connection without a control-plane assignment.
        self.assertNotIn('ZHIYUN_PASS', self.store.project(a, allowed_skills=set()))
        self.assertFalse((a.working_dir / '.config/finance/zhiyun.local.json').exists())

    def test_partial_secret_update_and_optimistic_revision(self):
        self.connect()
        rev = self.store.read()['revision']
        self.store.save_connection('zhiyun', {'username':'changed'}, True, rev)
        self.assertEqual(self.store.read()['connections']['zhiyun']['values']['password'], 'secret-demo')
        with self.assertRaises(ValueError):
            self.store.save_connection('zhiyun', {'username':'lost'}, True, rev)

    def test_reinstall_keeps_rules_and_config_and_removal_restores_package(self):
        self.connect()
        r = self.runtime()
        self.store.save_file(self.skill, 'config/rules.json', base64.b64encode(b'{"a":2}').decode(), self.store.read()['revision'])
        self.store.project(r)
        target = r.working_dir / 'workspaces/default/skills' / self.skill / 'config/rules.json'
        self.assertEqual(json.loads(target.read_text()), {'a':2})
        target.write_text('{"a":3}')  # new package installed
        self.store.project(r)
        self.assertEqual(json.loads(target.read_text()), {'a':2})
        self.store.delete_file(self.skill, 'config/rules.json', self.store.read()['revision'])
        self.store.project(r)
        self.assertEqual(json.loads(target.read_text()), {'a':1})
        self.assertEqual(json.loads((r.working_dir / '.config/finance/zhiyun.local.json').read_text())['password'], 'secret-demo')

    def test_revocation_removes_projected_secret_and_sessions(self):
        self.connect()
        r = self.runtime()
        self.store.project(r)
        directory = r.working_dir / '.config/finance'
        (directory / 'xingchen.playwright-state.json').write_text('{}')
        self.store.save_connection('zhiyun', {}, False, self.store.read()['revision'])
        self.store.project(r)
        self.assertFalse((directory / 'zhiyun.local.json').exists())

    def test_no_arbitrary_file_or_symlink_write(self):
        for path in ('../../config.json','scripts/run.py','config/kingdee.local.json'):
            with self.assertRaises(ValueError):
                self.store.save_file(self.skill,path,'e30=',0)
        r = self.runtime()
        outside = self.root / 'outside'
        outside.mkdir()
        (r.working_dir / '.config').symlink_to(outside, target_is_directory=True)
        self.connect()
        with self.assertRaises(ValueError):
            self.store.project(r)
        self.assertFalse((outside / 'finance').exists())

    def test_admin_only_api_and_audit_does_not_store_password(self):
        from fastapi import FastAPI, Request, HTTPException
        from fastapi.testclient import TestClient
        from qwenpaw.hub.finance_config_routes import FinanceConfigController
        resources = SimpleNamespace(service=SimpleNamespace(root_dir=self.root, registry=SimpleNamespace(list=lambda: [])), vault=self.vault, auth=SimpleNamespace(list_users=lambda: []))
        app = FastAPI()
        def require_admin(request: Request):
            if request.headers.get('authorization') != 'admin':
                raise HTTPException(403, 'Forbidden')
            return SimpleNamespace(user_id='admin')
        events=[]
        async def audit(*args): events.append(args[1:])
        FinanceConfigController(resources).install(app,require_admin,audit)
        with TestClient(app) as client:
            for method,path,body in [('GET','',None),('PUT','/connections/zhiyun',{}),('GET',f'/files/{self.skill}/config/rules.json',None),('PUT',f'/files/{self.skill}/config/rules.json',{}),('DELETE',f'/files/{self.skill}/config/rules.json',{}),('POST','/apply',{})]:
                self.assertEqual(client.request(method,'/api/hub/finance-config'+path,json=body).status_code,403)
            response=client.put('/api/hub/finance-config/connections/zhiyun',headers={'authorization':'admin'},json={'revision':0,'enabled':True,'values':{'username':'test','password':'hidden-secret'}})
            self.assertEqual(response.status_code,200)
            self.assertNotIn('hidden-secret',client.get('/api/hub/finance-config',headers={'authorization':'admin'}).text)
            self.assertNotIn('hidden-secret',json.dumps(events))

    def test_running_task_is_not_stopped_for_configuration_change(self):
        import asyncio
        from collections import defaultdict
        from unittest.mock import AsyncMock
        from fastapi import HTTPException
        from qwenpaw.hub.finance_config_routes import FinanceConfigController
        from qwenpaw.hub.models import RuntimeState
        self.connect()
        record=self.runtime();record.state=RuntimeState.RUNNING
        resources=SimpleNamespace(service=SimpleNamespace(root_dir=self.root,execute=AsyncMock()),vault=self.vault,locks=defaultdict(asyncio.Lock),changing=set(),assert_idle=AsyncMock(side_effect=HTTPException(409,'busy')))
        controller=FinanceConfigController(resources)
        result=asyncio.run(controller.prepare(SimpleNamespace(user_id='one'),record))
        self.assertIs(result,record)
        resources.service.execute.assert_not_awaited()
        self.assertFalse(resources.changing)

    def test_browser_state_kept_on_restart_but_removed_on_credential_change(self):
        self.store.save_connection('xingchen', {'username':'web','password':'pw'}, True,0)
        r=self.runtime(skills=['profit-loss-monthly-report'])
        env=self.store.project(r)
        state=Path(env['XINGCHEN_STATE_JSON']);state.write_text('{"cookies":[]}')
        self.store.project(r)
        self.assertTrue(state.exists())
        self.store.save_connection('xingchen',{'password':'new'},True,self.store.read()['revision'])
        self.store.project(r)
        self.assertFalse(state.exists())

    def test_config_page_values_and_agent_discovery_share_saved_connection(self):
        self.store.save_connection('zhiyun', {'username': 'demo', 'password': 'private-password', 'base': 'https://example.test', 'app_id': 'test-app'}, True, 0)
        overview = self.store.overview()['connections'][0]
        self.assertEqual(overview['values']['base'], 'https://example.test')
        self.assertNotIn('password', overview['values'])
        r = self.runtime(skills=['receivable-spot-check'])
        workspace = r.working_dir / 'workspaces/default'
        (workspace / 'AGENTS.md').write_text('# Existing instructions\nKeep this text.\n')
        env = self.store.project(r)
        self.assertEqual(json.loads(Path(env['ZHIYUN_LOCAL_JSON']).read_text())['app_id'], 'test-app')
        guide = (workspace / 'FINANCE_CONFIG.md').read_text()
        self.assertIn('receivable-spot-check', guide)
        self.assertIn(env['ZHIYUN_LOCAL_JSON'], guide)
        self.assertNotIn('private-password', guide)
        self.assertIn('FINANCE_CONFIG.md', (workspace / 'AGENTS.md').read_text())
        self.assertIn('Keep this text.', (workspace / 'AGENTS.md').read_text())
        self.store.project(r)
        self.assertEqual((workspace / 'AGENTS.md').read_text().count('<!-- finance-config:start -->'), 1)
        self.store.save_connection('zhiyun', {}, False, self.store.read()['revision'])
        self.store.project(r)
        self.assertNotIn('已配置，可复用', (workspace / 'FINANCE_CONFIG.md').read_text())
        self.assertFalse(Path(env['ZHIYUN_LOCAL_JSON']).exists())

    def test_mail_config_reuses_files_and_preserves_business_settings(self):
        self.store.save_connection('smtp', {'server': 'smtp.example.test', 'port': '465', 'sender_email': 'test@example.test', 'sender_name': 'Test', 'password': 'mail-secret'}, True, 0)
        r = self.runtime(skills=['receivables-mail', 'mail-feedback-collect'])
        workspace = r.working_dir / 'workspaces/default'
        config = workspace / 'skills/receivables-mail/config/smtp_config.json'
        config.write_text('{"custom_rule":"keep"}')
        env = self.store.project(r)
        saved = json.loads(config.read_text())
        self.assertEqual(saved['password'], 'mail-secret')
        self.assertEqual(saved['port'], 465)
        self.assertEqual(saved['custom_rule'], 'keep')
        self.assertNotIn('mail-secret', (workspace / 'FINANCE_CONFIG.md').read_text())
        self.store.save_connection('imap', {'imap_server': 'imap.example.test', 'imap_port': '993', 'email': 'test@example.test', 'password': 'imap-secret'}, True, self.store.read()['revision'])
        env = self.store.project(r)
        self.assertTrue(Path(env['IMAP_LOCAL_JSON']).exists())
        self.store.save_connection('smtp', {}, False, self.store.read()['revision'])
        self.store.project(r)
        self.assertNotIn('password', json.loads(config.read_text()))
        self.assertEqual(json.loads(config.read_text())['custom_rule'], 'keep')
        with self.assertRaises(ValueError):
            self.store.save_connection('imap', {'imap_port': '70000'}, True, self.store.read()['revision'])



if __name__ == '__main__':
    unittest.main()
