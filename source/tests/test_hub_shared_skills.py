import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from qwenpaw.hub.shared_skills import synchronize, needs_sync

def put(p, value):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(value))

class SharedSkillsTests(unittest.TestCase):
    def fixture(self, root, name):
        w=root/name; ws=w/'workspaces/default'; ws.mkdir(parents=True)
        put(w/'config.json', {'agents':{'profiles':{'default':{'workspace_dir':str(ws)}}}})
        put(w/'skill_pool/skill.json', {'skills':{'demo':{}}})
        return w,ws

    def test_shared_updates_preserve_private_data_and_remove_retired_code(self):
        with TemporaryDirectory() as temp:
            root=Path(temp);pool=root/'shared';put(pool/'skill.json',{'skills':{'demo':{'version_text':'1','tags':['custom']}}})
            (pool/'demo/scripts').mkdir(parents=True);(pool/'demo/SKILL.md').write_text('version one')
            (pool/'demo/scripts/old.py').write_text('old')
            a,wa=self.fixture(root,'a');b,wb=self.fixture(root,'b')
            private=wb/'skills/demo/工作区/input.txt';private.parent.mkdir(parents=True);private.write_text('private b')
            synchronize(a,pool);synchronize(b,pool)
            self.assertEqual((a/'skill_pool').resolve(),(b/'skill_pool').resolve())
            self.assertFalse(needs_sync(a,pool));self.assertEqual(private.read_text(),'private b')
            (pool/'demo/scripts/old.py').unlink();(pool/'demo/scripts/new.py').write_text('new')
            self.assertTrue(needs_sync(a,pool));synchronize(a,pool);synchronize(b,pool)
            self.assertFalse((wa/'skills/demo/scripts/old.py').exists())
            self.assertEqual((wa/'skills/demo/scripts/new.py').read_bytes(),(wb/'skills/demo/scripts/new.py').read_bytes())
            self.assertEqual(private.read_text(),'private b')
            put(pool/'skill.json',{'skills':{}});synchronize(b,pool)
            self.assertNotIn('demo',json.loads((wb/'skill.json').read_text())['skills'])
            self.assertEqual(private.read_text(),'private b')

    def test_new_agent_and_new_skill_are_synchronized(self):
        with TemporaryDirectory() as temp:
            root=Path(temp);pool=root/'shared';put(pool/'skill.json',{'skills':{'demo':{}}});(pool/'demo').mkdir();(pool/'demo/SKILL.md').write_text('a')
            w,ws=self.fixture(root,'a');synchronize(w,pool)
            new=w/'workspaces/new';new.mkdir();cfg=json.loads((w/'config.json').read_text());cfg['agents']['profiles']['new']={'workspace_dir':str(new)};put(w/'config.json',cfg)
            self.assertTrue(needs_sync(w,pool));synchronize(w,pool);self.assertTrue((new/'skills/demo/SKILL.md').exists())

    def test_unmerged_pool_is_not_discarded(self):
        with TemporaryDirectory() as temp:
            root=Path(temp);pool=root/'shared';put(pool/'skill.json',{'skills':{}});w,ws=self.fixture(root,'a')
            with self.assertRaises(ValueError):synchronize(w,pool)
            self.assertFalse((w/'skill_pool').is_symlink())
