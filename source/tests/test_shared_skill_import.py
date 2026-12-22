import io,json,zipfile,unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import qwenpaw.agents.skill_system.store as store
import qwenpaw.agents.skill_system.pool_service as poolmod
from qwenpaw.agents.skill_system.workspace_service import SkillService

def bundle(names):
    out=io.BytesIO()
    with zipfile.ZipFile(out,'w') as z:
        for name,value in names.items():
            z.writestr(name+'/SKILL.md',f'---\nname: {name}\ndescription: test skill\n---\n{value}')
    return out.getvalue()

class SharedImportTests(unittest.TestCase):
    def test_mixed_zip_skips_existing_name_and_imports_new(self):
        with TemporaryDirectory() as temp:
            root=Path(temp);shared=root/'shared';shared.mkdir();working=root/'working';working.mkdir();(working/'skill_pool').symlink_to(shared,target_is_directory=True)
            (shared/'skill.json').write_text(json.dumps({'skills':{}}))
            with patch('qwenpaw.constant.WORKING_DIR',working),patch.object(poolmod,'ensure_skill_pool_initialized'),patch.object(poolmod,'scan_skill_dir_or_raise'):
                service=poolmod.SkillPoolService()
                service.import_from_zip(bundle({'alpha':'original'}))
                before=(shared/'alpha/SKILL.md').read_bytes()
                result=service.import_from_zip(bundle({'alpha':'different','beta':'new'}))
                self.assertEqual(result['imported'],['beta'])
                self.assertEqual(result['skipped'],['alpha'])
                self.assertEqual((shared/'alpha/SKILL.md').read_bytes(),before)
                self.assertEqual(set(json.loads((shared/'skill.json').read_text())['skills']),{'alpha','beta'})

    def test_workspace_upload_also_enters_shared_pool(self):
        with TemporaryDirectory() as temp:
            root=Path(temp);shared=root/'shared';shared.mkdir();working=root/'working';working.mkdir();(working/'skill_pool').symlink_to(shared,target_is_directory=True);workspace=working/'workspaces/default';workspace.mkdir(parents=True)
            (shared/'skill.json').write_text(json.dumps({'skills':{}}))
            with patch('qwenpaw.constant.WORKING_DIR',working),patch.object(poolmod,'ensure_skill_pool_initialized'),patch.object(poolmod,'scan_skill_dir_or_raise'):
                result=SkillService(workspace).import_from_zip(bundle({'alpha':'new'}),enable=True)
                self.assertEqual(result['imported'],['alpha'])
                self.assertTrue((shared/'alpha/SKILL.md').exists())
                self.assertTrue((workspace/'skills/alpha/SKILL.md').exists())

    def test_directory_install_is_pooled_and_duplicate_does_not_overwrite(self):
        with TemporaryDirectory() as temp:
            root=Path(temp);shared=root/'shared';shared.mkdir();working=root/'working';working.mkdir();(working/'skill_pool').symlink_to(shared,target_is_directory=True);workspace=working/'workspaces/default';workspace.mkdir(parents=True)
            (shared/'skill.json').write_text(json.dumps({'skills':{}}))
            src=root/'source';src.mkdir();(src/'SKILL.md').write_text('---\nname: alpha\ndescription: fixture\n---\noriginal')
            with patch('qwenpaw.constant.WORKING_DIR',working),patch.object(poolmod,'ensure_skill_pool_initialized'),patch.object(poolmod,'scan_skill_dir_or_raise'):
                service=SkillService(workspace)
                result=service.install_skill_directory(src,enable=False)
                self.assertTrue(result['success']);self.assertTrue((shared/'alpha/SKILL.md').exists())
                before=(shared/'alpha/SKILL.md').read_bytes()
                (src/'SKILL.md').write_text('---\nname: alpha\ndescription: fixture\n---\nchanged')
                result=service.install_skill_directory(src,enable=True)
                self.assertTrue(result['skipped']);self.assertEqual((shared/'alpha/SKILL.md').read_bytes(),before)
