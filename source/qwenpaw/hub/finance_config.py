"""Shared, encrypted finance settings and private runtime projections.

Configuration is independent of installed skills. Only administrators write it.
Runtime access follows installed/enabled skills; this is not per-tool isolation.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import re
import threading
import uuid
import zipfile
from pathlib import Path, PurePosixPath

from .resource_assignments import read_json

CONNECTIONS = {
    'zhiyun': {
        'title': '智云', 'filename': 'zhiyun.local.json',
        'fields': ['username', 'password', 'base', 'app_id', 'account_id'],
        'required': ['username', 'password'],
        'skills': ['order-nine-am-summary', 'receivable-spot-check', 'receivable-writeoff-daily', 'sales-invoice-and-receipt-kingdee-import'],
    },
    'kingdee': {
        'title': '金蝶开放平台', 'filename': 'kingdee.local.json',
        'fields': ['client_id', 'client_secret', 'app_key', 'app_secret', 'account_id', 'service_id', 'account_name', 'company_name', 'domain', 'outer_instance_id', 'group_name'],
        'required': ['client_id', 'client_secret', 'app_key', 'app_secret'],
        'skills': ['sales-invoice-and-receipt-kingdee-import', 'supplier-payment-kingdee-import', 'profit-loss-monthly-report'],
    },
    'xingchen': {
        'title': '星辰网页登录', 'filename': 'xingchen.local.json',
        'fields': ['username', 'password'], 'required': ['username', 'password'],
        'skills': ['sales-invoice-and-receipt-kingdee-import', 'profit-loss-monthly-report', 'entity-statements-consolidate'],
    },
    'smtp': {
        'title': '邮件发送 SMTP', 'filename': 'smtp.local.json',
        'fields': ['server', 'port', 'sender_email', 'sender_name', 'password'],
        'required': ['server', 'port', 'sender_email', 'sender_name', 'password'],
        'skills': ['budget-daily-mail', 'receivables-mail'],
    },
    'imap': {
        'title': '邮件接收 IMAP', 'filename': 'imap.local.json',
        'fields': ['imap_server', 'imap_port', 'email', 'password'],
        'required': ['imap_server', 'imap_port', 'email', 'password'],
        'skills': ['mail-feedback-collect'],
    },
    'storage': {
        'title': '劳务共享盘 SMB', 'filename': 'storage.local.json',
        'fields': ['username', 'password', 'root_template'],
        'required': ['username', 'password', 'root_template'],
        'skills': ['labor-payment-invoice-check'],
    },
    'kingdee-pl': {
        'title': '金蝶月度账套配置', 'filename': 'kingdee-pl.local.json',
        'fields': ['accounts'], 'required': ['accounts'],
        'skills': ['profit-loss-monthly-report'],
    },
}
TENANT = '__qwenpaw_hub_system__'
SCOPE = 'finance-config'
NAME = 'FINANCE_CONFIG_DOCUMENT'
ADAPTER_VERSION = 4
MAX_FILE = 8 * 1024 * 1024
SECRET_FIELDS = {'password', 'client_secret', 'app_secret', 'app_key', 'accounts'}
LOCK = threading.RLock()
SUFFIXES = {'.json', '.md', '.txt', '.csv', '.xlsx', '.xls', '.yaml', '.yml'}


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def safe_child(root: Path, relative: str) -> Path:
    parts = PurePosixPath(relative).parts
    if not parts or any(x in {'.', '..'} for x in parts) or '\\' in relative or PurePosixPath(relative).is_absolute():
        raise ValueError('配置路径不合法')
    current = root
    for part in parts:
        current = current / part
        if current.is_symlink():
            raise ValueError('配置路径不能包含符号链接')
    if not current.resolve().is_relative_to(root.resolve()):
        raise ValueError('配置路径超出运行目录')
    return current


def atomic_write(path: Path, content: bytes):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = path.with_name('.' + path.name + '.' + uuid.uuid4().hex)
    try:
        fd = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, 'wb') as stream:
            stream.write(content)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


class FinanceConfigStore:
    def __init__(self, root: Path, vault):
        self.root = Path(root)
        self.vault = vault
        self.pool = self.root / 'shared_skill_pool'

    def read(self):
        # The service and HTTP controller own different vault instances.
        self.vault.clear_tenant_cache(TENANT)
        raw = self.vault.get(tenant_id=TENANT, scope=SCOPE, name=NAME)
        return json.loads(raw) if raw else {'revision': 0, 'connections': {}, 'files': {}}

    def _save(self, document):
        document['revision'] += 1
        self.vault.put(tenant_id=TENANT, scope=SCOPE, name=NAME,
                       value=json.dumps(document, ensure_ascii=False), trusted=True)
        return document['revision']

    def _checked(self, revision):
        document = self.read()
        if type(revision) is not int or revision != document['revision']:
            raise ValueError('配置已被其他管理员修改，请刷新后重试')
        return document

    def save_connection(self, kind, values, enabled, revision):
        spec = CONNECTIONS.get(kind)
        if spec is None or not isinstance(values, dict) or type(enabled) is not bool:
            raise ValueError('连接配置格式不正确')
        if set(values) - set(spec['fields']):
            raise ValueError('包含不支持的配置字段')
        if len(json.dumps(values)) > 256000:
            raise ValueError('连接配置过大')
        with LOCK:
            document = self._checked(revision)
            previous = document['connections'].get(kind, {}).get('values', {})
            merged = dict(previous)
            for key, value in values.items():
                if value is None:  # explicit clearing, blank fields in UI are omitted
                    merged.pop(key, None)
                elif key == 'accounts':
                    if not isinstance(value, dict) or not value or any(not isinstance(row, dict) for row in value.values()):
                        raise ValueError('账套配置必须是非空 JSON 对象，每个公司对应一个账套对象')
                    merged[key] = value
                elif not isinstance(value, str) or len(value) > 8000:
                    raise ValueError('连接字段必须是文本')
                elif value.strip():
                    merged[key] = value.strip()
            for key in ('port', 'imap_port'):
                if merged.get(key) and (not merged[key].isdigit() or not 1 <= int(merged[key]) <= 65535):
                    raise ValueError('端口必须为 1 到 65535 的整数')
            if enabled and any(not merged.get(key) for key in spec['required']):
                raise ValueError('请填写所有必填字段后再启用')
            document['connections'][kind] = {'enabled': enabled, 'values': merged}
            return self._save(document)

    def catalog(self):
        return read_json(self.pool / 'skill.json').get('skills', {})

    def _eligible(self, skill, relative):
        if skill not in self.catalog() or '/' in skill or '\\' in skill:
            raise ValueError('技能不存在')
        path = PurePosixPath(relative)
        if (len(path.parts) < 2 or path.parts[0] not in {'config', 'templates'}
                or path.suffix.lower() not in SUFFIXES
                or '.local.' in path.name or 'example' in path.name.lower()):
            raise ValueError('仅支持技能已有的业务规则或模板；凭据请在系统连接中配置')
        target = safe_child(self.pool / skill, relative)
        if not target.is_file():
            raise ValueError('对应配置文件已不在技能中，请先检查技能版本')
        return target

    def files(self):
        result = []
        for skill, metadata in self.catalog().items():
            if metadata.get('tags') and '办公文档' in metadata['tags']:
                continue
            for folder in ('config', 'templates'):
                for path in (self.pool / skill / folder).rglob('*'):
                    if not path.is_file():
                        continue
                    relative = path.relative_to(self.pool / skill).as_posix()
                    try:
                        self._eligible(skill, relative)
                    except ValueError:
                        continue
                    result.append({'skill': skill, 'display_name': metadata.get('display_name') or skill,
                                   'path': relative, 'size': path.stat().st_size})
        return result

    def overview(self):
        document = self.read()
        connections = []
        for kind, spec in CONNECTIONS.items():
            stored = document['connections'].get(kind, {})
            connections.append({'id': kind, **spec, 'enabled': stored.get('enabled', False),
                                'configured_fields': list(stored.get('values', {})),
                                'values': {key: value for key, value in stored.get('values', {}).items() if key not in SECRET_FIELDS}})
        files = self.files()
        for file in files:
            saved = document['files'].get(file['skill'] + '/' + file['path'])
            file['customized'] = saved is not None
            if saved:
                file['size'] = saved['size']
        unresolved = [key for key in document['files'] if key not in {f['skill'] + '/' + f['path'] for f in files}]
        return {'revision': document['revision'], 'connections': connections, 'files': files,
                'unresolved_files': unresolved}

    def get_file(self, skill, relative):
        source = self._eligible(skill, relative)
        override = self.read()['files'].get(skill + '/' + relative)
        return base64.b64decode(override['content']) if override else source.read_bytes()

    def save_file(self, skill, relative, content, revision):
        self._eligible(skill, relative)
        if not isinstance(content, str) or len(content) > MAX_FILE * 1.4:
            raise ValueError('单个配置文件不能超过 8 MB')
        try:
            data = base64.b64decode(content, validate=True)
            if len(data) > MAX_FILE or not data:
                raise ValueError()
            suffix = PurePosixPath(relative).suffix.lower()
            if suffix == '.json':
                json.loads(data)
            elif suffix in {'.md', '.txt', '.csv', '.yaml', '.yml'}:
                data.decode('utf-8-sig')
            elif suffix == '.xlsx':
                with zipfile.ZipFile(io.BytesIO(data)) as archive:
                    if '[Content_Types].xml' not in archive.namelist() or 'xl/workbook.xml' not in archive.namelist():
                        raise ValueError()
        except (ValueError, UnicodeError, zipfile.BadZipFile):
            raise ValueError('文件为空、超限或内容与文件类型不一致') from None
        with LOCK:
            document = self._checked(revision)
            document['files'][skill + '/' + relative] = {'content': content, 'size': len(data)}
            return self._save(document)

    def delete_file(self, skill, relative, revision):
        self._eligible(skill, relative)
        with LOCK:
            document = self._checked(revision)
            document['files'].pop(skill + '/' + relative, None)
            return self._save(document)

    def workspaces(self, working):
        profiles = read_json(working / 'config.json').get('agents', {}).get('profiles', {})
        result = []
        for aid, profile in profiles.items():
            if not profile.get('enabled', True):
                continue
            workspace = Path(profile.get('workspace_dir') or working / 'workspaces' / aid)
            if not workspace.is_absolute():
                workspace = working / workspace
            if not workspace.resolve().is_relative_to(working.resolve()):
                raise ValueError('智能体工作区不在所属运行目录中')
            workspace = safe_child(working, workspace.relative_to(working).as_posix())
            names = {name for name, ref in read_json(workspace / 'skill.json').get('skills', {}).items()
                     if ref.get('enabled', True) and '/' not in name and '\\' not in name}
            result.append((workspace, names))
        return result

    def needs_projection(self, record):
        revision = self.read()['revision']
        if not revision:
            return False
        stamp = read_json(record.working_dir / '.finance-config.json')
        return stamp.get('revision') != revision or stamp.get('adapter_version') != ADAPTER_VERSION

    def project(self, record, allowed_skills=None):
        document = self.read()
        if not document['revision']:
            return {}
        working = record.working_dir
        workspaces = self.workspaces(working)
        if allowed_skills is not None:
            workspaces = [(workspace, names & set(allowed_skills)) for workspace, names in workspaces]
        installed = set().union(*(names for _, names in workspaces)) if workspaces else set()
        directory = safe_child(working, '.config/finance')
        stamp_path = safe_child(working, '.finance-config.json')
        previous = read_json(stamp_path)
        fingerprints, env = {}, {}
        for kind, spec in CONNECTIONS.items():
            stored = document['connections'].get(kind, {})
            active = stored.get('enabled') and installed.intersection(spec['skills'])
            target = safe_child(working, '.config/finance/' + spec['filename'])
            if not active:
                if kind in previous.get('connections', {}):
                    target.unlink(missing_ok=True)
                continue
            values = dict(stored['values'])
            if kind == 'zhiyun':
                # Spot-check requires both fields; other fetchers default them.
                values['base_url'] = values.get('base') or os.environ.get('ZHIYUN_BASE', '')
                values['app_id'] = values.get('app_id') or os.environ.get('ZHIYUN_APP_ID', '')
            for key in ('port', 'imap_port'):
                if values.get(key):
                    values[key] = int(values[key])
            fingerprints[kind] = digest(values)
            if previous.get('connections', {}).get(kind) != fingerprints[kind] or not target.exists():
                atomic_write(target, json.dumps(values, ensure_ascii=False).encode())
            env[kind.upper().replace('-', '_') + '_LOCAL_JSON'] = str(target)
            if kind == 'zhiyun':
                env.update(ZHIYUN_USER=values['username'], ZHIYUN_PASS=values['password'], ZHIYUN_PASSWORD=values['password'])
                env['ZHIYUN_BASE'] = values['base_url']
                env['ZHIYUN_APP_ID'] = values['app_id']
                for key, name in [('base', 'ZHIYUN_BASE'), ('account_id','ZHIYUN_ACCOUNT_ID')]:
                    if values.get(key):
                        env[name] = values[key]
            if kind == 'xingchen':
                env.update(XINGCHEN_USER=values['username'], XINGCHEN_PASSWORD=values['password'])
                env['XINGCHEN_STATE_JSON'] = str(safe_child(working, '.config/finance/xingchen.playwright-state.json'))
        if previous.get('connections', {}).get('xingchen') != fingerprints.get('xingchen'):
            state = safe_child(working, '.config/finance/xingchen.playwright-state.json')
            state.unlink(missing_ok=True)
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        directory.chmod(0o700)
        # Only restored targets from our own manifest are considered. Revalidate
        # all paths against the current package; never trust a runtime's paths.
        overlays = []
        for workspace, names in workspaces:
            for key in set(document['files']) | set(previous.get('files', [])):
                skill, _, relative = key.partition('/')
                if skill not in names:
                    continue
                try:
                    source = self._eligible(skill, relative)
                except ValueError:
                    continue  # visible as unresolved_files in administrator UI
                destination = safe_child(working, (workspace / 'skills' / skill / relative).relative_to(working).as_posix())
                entry = document['files'].get(key)
                atomic_write(destination, base64.b64decode(entry['content']) if entry else source.read_bytes())
                if entry:
                    overlays.append(key)
            # Nine-o'clock fetch supports env but its documentation also names
            # this file. Keep the private compatibility file out of the pool.
            if 'order-nine-am-summary' in names and 'zhiyun' in fingerprints:
                target = safe_child(working, (workspace / 'skills/order-nine-am-summary/config.local.json').relative_to(working).as_posix())
                login = dict(document['connections']['zhiyun']['values'])
                login['base_url'] = login.get('base') or os.environ.get('ZHIYUN_BASE', '')
                login['app_id'] = login.get('app_id') or os.environ.get('ZHIYUN_APP_ID', '')
                atomic_write(target, json.dumps(login).encode())
            elif 'zhiyun' in previous.get('connections', {}):
                target = safe_child(working, (workspace / 'skills/order-nine-am-summary/config.local.json').relative_to(working).as_posix())
                target.unlink(missing_ok=True)
            # Mail scripts retain their existing file interfaces. Keep business
            # mappings while replacing only centrally managed connection fields.
            for kind, skill, relative in (
                ('smtp', 'receivables-mail', 'config/smtp_config.json'),
                ('imap', 'mail-feedback-collect', 'config/email_config.json'),
            ):
                target = safe_child(working, (workspace / 'skills' / skill / relative).relative_to(working).as_posix())
                permitted = skill in names or (kind == 'smtp' and 'budget-daily-mail' in names)
                if kind in fingerprints and permitted:
                    content = read_json(target)
                    content.update(read_json(directory / CONNECTIONS[kind]['filename']))
                    atomic_write(target, json.dumps(content, ensure_ascii=False).encode())
                elif kind in previous.get('connections', {}) and target.is_file():
                    content = read_json(target)
                    for key in CONNECTIONS[kind]['fields']:
                        content.pop(key, None)
                    atomic_write(target, json.dumps(content, ensure_ascii=False).encode())
            guide = [
                '# 平台财务连接配置',
                '执行相关技能前先查本表。已配置时读取指定文件或让脚本直接读取，复用已有参数，不重复索要账号或密钥。',
                '仅缺失或实际认证失败时说明缺少什么，由管理员在 Hub → 财务配置中心维护。',
                '仅将凭据用于用户要求的操作；不要在回答或日志中输出密码、密钥、令牌或完整配置内容。',
                f'配置版本：{document["revision"]}。已配置表示已保存并启用，不代表上游连接已验证。',
                '',
            ]
            for kind, spec in CONNECTIONS.items():
                relevant = names.intersection(spec['skills'])
                if not relevant:
                    continue
                status = '已配置，可复用' if kind in fingerprints else '未配置或未启用，请管理员补齐'
                guide.append(f"- {spec['title']}：{status}；适用技能：{', '.join(sorted(relevant))}")
                if kind in fingerprints:
                    guide.append(f"  配置文件：`{directory / spec['filename']}`")
                    guide.append(f"  环境变量：`{kind.upper().replace('-', '_')}_LOCAL_JSON`")
            if len(guide) == 6:
                guide.append('当前智能体没有需要这些系统连接的已授权技能。')
            atomic_write(safe_child(working, (workspace / 'FINANCE_CONFIG.md').relative_to(working).as_posix()), ('\n'.join(guide) + '\n').encode())
            agents = safe_child(working, (workspace / 'AGENTS.md').relative_to(working).as_posix())
            original = agents.read_text() if agents.exists() else ''
            block = '<!-- finance-config:start -->\n## 平台财务配置\n执行财务技能前先读取工作区 `FINANCE_CONFIG.md`，按其中路径复用管理员配置。仅配置缺失或认证失败时再询问；密码、密钥与令牌不输出到聊天。\n<!-- finance-config:end -->'
            pattern = r'<!-- finance-config:start -->.*?<!-- finance-config:end -->'
            updated = re.sub(pattern, lambda _: block, original, flags=re.DOTALL) if re.search(pattern, original, flags=re.DOTALL) else original.rstrip() + '\n\n' + block + '\n'
            atomic_write(agents, updated.encode())
        atomic_write(stamp_path, json.dumps({'revision': document['revision'], 'adapter_version': ADAPTER_VERSION, 'connections': fingerprints,
                                             'files': sorted(set(overlays))}).encode())
        return env
