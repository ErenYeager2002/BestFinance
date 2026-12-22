import importlib.util
import json
import os
import sys
import types
from pathlib import Path
from unittest.mock import patch

import pytest


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding='utf-8')


@pytest.fixture
def env(tmp_path):
    package = types.ModuleType('sync_test')
    package.__path__ = []
    sys.modules['sync_test'] = package
    dependency = types.ModuleType('sync_test.resource_assignments')
    dependency.read_json = read_json
    dependency.write_json = write_json
    sys.modules[dependency.__name__] = dependency
    source = os.environ.get('QWENPAW_SHARED_SKILLS_FILE')
    if source is None:
        adjacent = Path(__file__).with_name('shared_skills.py')
        source = adjacent if adjacent.exists() else importlib.util.find_spec('qwenpaw.hub.shared_skills').origin
    spec = importlib.util.spec_from_file_location('sync_test.shared_skills', source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    working, pool = tmp_path / 'working', tmp_path / 'pool'
    workspace = working / 'workspaces' / 'default'
    workspace.mkdir(parents=True)
    write_json(working / 'config.json', {'agents': {'profiles': {'default': {'workspace_dir': str(workspace)}}}})
    write_json(pool / 'skill.json', {'skills': {'example': {'version_text': '1'}}})
    (pool / 'example').mkdir()
    (pool / 'example' / 'SKILL.md').write_text('version one', encoding='utf-8')
    (pool / 'example' / 'script.py').write_text('version one code', encoding='utf-8')
    # Only link creation is stubbed: Windows test runner has no symlink privilege.
    with patch.object(Path, 'symlink_to', return_value=None):
        yield module, working, pool, workspace


def test_legacy_sync_preserves_coworker_package_and_metadata(env):
    module, working, pool, workspace = env
    target = workspace / 'skills' / 'example'
    target.mkdir(parents=True)
    (target / 'SKILL.md').write_text('coworker instructions', encoding='utf-8')
    (target / 'script.py').write_text('version one code', encoding='utf-8')
    write_json(workspace / 'skill.json', {'skills': {'example': {'metadata': {'version_text': 'private'}, 'enabled': True}}})
    write_json(working / '.shared-skills.json', {'files': {'example': ['SKILL.md', 'script.py']}, 'agents': ['default']})
    (pool / 'example' / 'script.py').write_text('version two code', encoding='utf-8')
    module.synchronize(working, pool)
    assert (target / 'SKILL.md').read_text() == 'coworker instructions'
    assert (target / 'script.py').read_text() == 'version one code'
    assert read_json(workspace / 'skill.json')['skills']['example']['metadata']['version_text'] == 'private'


def test_unmodified_package_receives_update_but_modified_workspace_does_not(env):
    module, working, pool, workspace = env
    second = working / 'workspaces' / 'other'
    second.mkdir()
    config = read_json(working / 'config.json')
    config['agents']['profiles']['other'] = {'workspace_dir': str(second)}
    write_json(working / 'config.json', config)
    module.synchronize(working, pool)
    target = workspace / 'skills' / 'example'
    (target / 'script.py').write_text('private modified code', encoding='utf-8')
    (pool / 'example' / 'script.py').write_text('version two code', encoding='utf-8')
    (pool / 'example' / 'SKILL.md').write_text('version two', encoding='utf-8')
    write_json(pool / 'skill.json', {'skills': {'example': {'version_text': '2'}}})
    module.synchronize(working, pool)
    module.synchronize(working, pool)
    assert (target / 'script.py').read_text() == 'private modified code'
    assert (target / 'SKILL.md').read_text() == 'version one'
    assert (second / 'skills' / 'example' / 'script.py').read_text() == 'version two code'
    assert read_json(workspace / 'skill.json')['skills']['example']['metadata']['version_text'] == '1'
    assert read_json(second / 'skill.json')['skills']['example']['metadata']['version_text'] == '2'
    state = read_json(working / '.shared-skills.json')
    assert state['preserved']['workspaces/default']['example']['files'] == ['script.py']
    assert not state['preserved']['workspaces/other']


def test_modified_file_shared_deletion_preserves_entire_skill(env):
    module, working, pool, workspace = env
    module.synchronize(working, pool)
    target = workspace / 'skills' / 'example'
    (target / 'script.py').write_text('private modified code', encoding='utf-8')
    (pool / 'example' / 'script.py').rename(pool / 'retired.py')
    (pool / 'example' / 'SKILL.md').write_text('new instructions', encoding='utf-8')
    module.synchronize(working, pool)
    module.synchronize(working, pool)
    assert (target / 'script.py').read_text() == 'private modified code'
    assert (target / 'SKILL.md').read_text() == 'version one'


def test_unmodified_shared_deletion_is_recoverable(env):
    module, working, pool, workspace = env
    module.synchronize(working, pool)
    (pool / 'example' / 'script.py').rename(pool / 'retired.py')
    module.synchronize(working, pool)
    assert not (workspace / 'skills' / 'example' / 'script.py').exists()
    backups = list((working / '.shared-skill-backups').rglob('script.py'))
    assert backups
    assert all(path.read_text() == 'version one code' for path in backups)


def test_local_file_deletion_is_preserved(env):
    module, working, pool, workspace = env
    module.synchronize(working, pool)
    target = workspace / 'skills' / 'example'
    (target / 'script.py').rename(workspace / 'retired.py')
    (pool / 'example' / 'SKILL.md').write_text('new instructions', encoding='utf-8')
    module.synchronize(working, pool)
    assert not (target / 'script.py').exists()
    assert (target / 'SKILL.md').read_text() == 'version one'


def test_private_addition_collision_does_not_overwrite_or_partially_update(env):
    module, working, pool, workspace = env
    module.synchronize(working, pool)
    target = workspace / 'skills' / 'example'
    (target / 'extra.py').write_text('coworker extra', encoding='utf-8')
    (pool / 'example' / 'extra.py').write_text('different shared extra', encoding='utf-8')
    (pool / 'example' / 'script.py').write_text('new shared code', encoding='utf-8')
    module.synchronize(working, pool)
    assert (target / 'extra.py').read_text() == 'coworker extra'
    assert (target / 'script.py').read_text() == 'version one code'


def test_unmanaged_addition_survives_normal_update(env):
    module, working, pool, workspace = env
    module.synchronize(working, pool)
    target = workspace / 'skills' / 'example'
    (target / 'extra.py').write_text('coworker extra', encoding='utf-8')
    (pool / 'example' / 'script.py').write_text('new shared code', encoding='utf-8')
    module.synchronize(working, pool)
    assert (target / 'extra.py').read_text() == 'coworker extra'
    assert (target / 'script.py').read_text() == 'new shared code'


def test_recreated_workspace_does_not_reuse_old_baseline(env):
    module, working, pool, workspace = env
    module.synchronize(working, pool)
    workspace.rename(workspace.with_name('old-default'))
    workspace.mkdir()
    module.synchronize(working, pool)
    assert (workspace / 'skills' / 'example' / 'script.py').read_text() == 'version one code'


def test_same_agent_reassigned_to_new_workspace_is_initialized(env):
    module, working, pool, workspace = env
    module.synchronize(working, pool)
    replacement = workspace.with_name('replacement')
    replacement.mkdir()
    config = read_json(working / 'config.json')
    config['agents']['profiles']['default']['workspace_dir'] = str(replacement)
    write_json(working / 'config.json', config)
    module.synchronize(working, pool)
    assert (replacement / 'skills' / 'example' / 'script.py').read_text() == 'version one code'


def test_catalog_skill_removal_keeps_private_source_files(env):
    module, working, pool, workspace = env
    module.synchronize(working, pool)
    target = workspace / 'skills' / 'example'
    (target / 'script.py').write_text('private modified code', encoding='utf-8')
    write_json(pool / 'skill.json', {'skills': {}})
    module.synchronize(working, pool)
    assert (target / 'script.py').read_text() == 'private modified code'
    assert 'example' not in read_json(workspace / 'skill.json')['skills']


def test_pool_change_before_writes_fails_without_changing_private_files(env, monkeypatch):
    module, working, pool, workspace = env
    module.synchronize(working, pool)
    target = workspace / 'skills' / 'example'
    (target / 'script.py').write_text('coworker extra change', encoding='utf-8')
    real_digest = module.catalog_digest
    def change_then_digest(path):
        (pool / 'example' / 'SKILL.md').write_text('concurrent pool change', encoding='utf-8')
        return real_digest(path)
    monkeypatch.setattr(module, 'catalog_digest', change_then_digest)
    with pytest.raises(ValueError, match='共享技能'):
        module._synchronize_locked(working, pool)
    assert (target / 'script.py').read_text() == 'coworker extra change'
    assert (target / 'SKILL.md').read_text() == 'version one'


def test_source_changes_after_install_retry_does_not_mistake_own_writes_for_edits(env, monkeypatch):
    module, working, pool, workspace = env
    module.synchronize(working, pool)
    (pool / 'example' / 'script.py').write_text('version two code', encoding='utf-8')
    real_digest = module.catalog_digest
    calls = 0
    def change_at_final_check(path):
        nonlocal calls
        calls += 1
        if calls == 2:
            (pool / 'example' / 'script.py').write_text('version three code', encoding='utf-8')
        return real_digest(path)
    with monkeypatch.context() as m:
        m.setattr(module, 'catalog_digest', change_at_final_check)
        with pytest.raises(ValueError, match='共享技能'):
            module._synchronize_locked(working, pool)
    module.synchronize(working, pool)
    assert (workspace / 'skills' / 'example' / 'script.py').read_text() == 'version three code'
    assert not read_json(working / '.shared-skills.json')['preserved']['workspaces/default']


def test_mid_write_failure_restores_package_and_retry_succeeds(env, monkeypatch):
    module, working, pool, workspace = env
    module.synchronize(working, pool)
    target = workspace / 'skills' / 'example'
    (pool / 'example' / 'SKILL.md').write_text('version two instructions', encoding='utf-8')
    (pool / 'example' / 'script.py').write_text('version two code', encoding='utf-8')
    original_write = Path.write_bytes
    original_replace = Path.replace
    def fail_write(path, data):
        if path == target / 'script.py':
            raise OSError('injected storage failure')
        return original_write(path, data)
    def fail_replace(path, destination):
        if 'staged' in path.parts and path.name == 'script.py':
            raise OSError('injected storage failure')
        return original_replace(path, destination)
    with monkeypatch.context() as m:
        m.setattr(Path, 'write_bytes', fail_write)
        m.setattr(Path, 'replace', fail_replace)
        with pytest.raises(OSError, match='injected'):
            module.synchronize(working, pool)
    assert (target / 'SKILL.md').read_text() == 'version one'
    assert (target / 'script.py').read_text() == 'version one code'
    module.synchronize(working, pool)
    assert (target / 'SKILL.md').read_text() == 'version two instructions'
    assert (target / 'script.py').read_text() == 'version two code'


def test_coworker_edit_during_publish_survives_and_completed_files_roll_back(env, monkeypatch):
    module, working, pool, workspace = env
    module.synchronize(working, pool)
    target = workspace / 'skills' / 'example'
    (pool / 'example' / 'SKILL.md').write_text('version two instructions', encoding='utf-8')
    (pool / 'example' / 'script.py').write_text('version two code', encoding='utf-8')
    original_write = Path.write_bytes
    original_replace = Path.replace
    def write_and_edit(path, data):
        result = original_write(path, data)
        if path == target / 'SKILL.md':
            original_write(target / 'script.py', b'coworker concurrent edit')
        return result
    def replace_and_edit(path, destination):
        result = original_replace(path, destination)
        if 'staged' in path.parts and path.name == 'SKILL.md':
            original_write(target / 'script.py', b'coworker concurrent edit')
        return result
    with monkeypatch.context() as m:
        m.setattr(Path, 'write_bytes', write_and_edit)
        m.setattr(Path, 'replace', replace_and_edit)
        with pytest.raises(ValueError, match='工作区技能'):
            module.synchronize(working, pool)
    assert (target / 'SKILL.md').read_text() == 'version one'
    assert (target / 'script.py').read_text() == 'coworker concurrent edit'


def test_public_sync_retries_transient_source_change_and_preserves_edits(env, monkeypatch):
    module, working, pool, workspace = env
    module.synchronize(working, pool)
    target = workspace / 'skills' / 'example'
    (target / 'script.py').write_text('coworker edit', encoding='utf-8')
    real = module.catalog_digest
    count = 0
    def once(path):
        nonlocal count
        count += 1
        if count == 1:
            (pool / 'example' / 'SKILL.md').write_text('published version', encoding='utf-8')
        return real(path)
    monkeypatch.setattr(module, 'catalog_digest', once)
    module.synchronize(working, pool)
    assert (target / 'script.py').read_text() == 'coworker edit'
    assert read_json(working / ".shared-skills.json")["digest"] == real(pool)


def test_public_sync_limits_retries(env, monkeypatch):
    module, working, pool, workspace = env
    count = 0
    def busy(*args):
        nonlocal count
        count += 1
        raise module.SharedSkillSyncBusy('共享技能变化')
    monkeypatch.setattr(module, '_synchronize_locked', busy)
    with pytest.raises(module.SharedSkillSyncBusy):
        module.synchronize(working, pool)
    assert count == 3
