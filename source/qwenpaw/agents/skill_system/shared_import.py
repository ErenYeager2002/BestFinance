"""Shared administrator imports use one name namespace and one file lock."""

from functools import wraps
import io
import zipfile
from .store import get_skill_pool_dir, _file_write_lock


def shared_import_lock(method):
    @wraps(method)
    def locked(*args, **kwargs):
        pool = get_skill_pool_dir()
        if pool.is_symlink():
            with _file_write_lock(pool / ".shared-import.lock"):
                return method(*args, **kwargs)
        return method(*args, **kwargs)

    return locked


def import_workspace_zip(
    service, data, enable, target_name=None, rename_map=None
):
    from .pool_service import SkillPoolService

    pool = SkillPoolService()
    result = pool.import_from_zip(
        data, target_name=target_name, rename_map=rename_map
    )
    for name in result.get("imported", []):
        copied = pool.download_to_workspace(name, service.workspace_dir)
        if not copied.get("success"):
            raise ValueError("技能已入共享池，但当前智能体安装失败：" + name)
        if enable:
            service.enable_skill(name)
        else:
            service.disable_skill(name)
    return {**result, "enabled": enable and bool(result.get("imported"))}


def import_workspace_directory(service, source, name, enable):
    from ...hub.shared_skills import package_files

    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as archive:
        for rel, path in package_files(source).items():
            archive.writestr("skill/" + rel, path.read_bytes())
    result = import_workspace_zip(service, data.getvalue(), enable, name)
    skipped = name in result.get("skipped", [])
    return {
        "success": bool(result.get("imported")) or skipped,
        "name": name,
        "enabled": enable and not skipped,
        "skipped": skipped,
    }
