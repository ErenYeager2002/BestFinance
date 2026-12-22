import json
from pathlib import Path
import test_finance_config_center as fixtures


class LaborStorageTests(fixtures.FinanceConfigTests):
    def test_storage_secret_only_reaches_assigned_skill(self):
        self.store.save_connection('storage', {
            'username': 'test-reader', 'password': 'test-storage-secret',
            'root_template': r'\\192.0.2.1\test\{month}',
        }, True, 0)
        allowed=self.runtime('allowed', ['labor-payment-invoice-check'])
        denied=self.runtime('denied', ['labor-invoice-check'])
        env=self.store.project(allowed)
        config=json.loads(Path(env['STORAGE_LOCAL_JSON']).read_text())
        self.assertEqual(config['username'],'test-reader')
        self.assertEqual(config['password'],'test-storage-secret')
        self.assertNotIn('STORAGE_LOCAL_JSON',self.store.project(denied))
        self.assertNotIn('test-storage-secret',json.dumps(self.store.overview()))
        guide=(allowed.working_dir/'workspaces/default/FINANCE_CONFIG.md').read_text()
        self.assertIn('storage.local.json',guide)
        self.assertNotIn('test-storage-secret',guide)
