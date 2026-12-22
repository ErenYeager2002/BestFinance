"""Administrator-only finance configuration API and idle-boundary activation."""
from __future__ import annotations

import base64
import json

from fastapi import Depends, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from .finance_config import FinanceConfigStore, MAX_FILE
from .models import RuntimeState


class FinanceConfigController:
    def __init__(self, resources):
        self.resources = resources
        self.service = resources.service
        self.store = FinanceConfigStore(self.service.root_dir, resources.vault)

    async def prepare(self, user, record):
        if not await run_in_threadpool(self.store.needs_projection, record):
            return record
        async with self.resources.locks[user.user_id]:
            self.resources.changing.add(user.user_id)
            try:
                try:
                    await self.resources.assert_idle(record)
                except HTTPException as exc:
                    if exc.status_code == 409:
                        return record
                    raise
                running = record.state is RuntimeState.RUNNING
                if running:
                    record = await self.service.execute('stop', record.runtime_id)
                    # Startup projects both the authorized skill catalog and
                    # its configuration through runtime_environment.
                    record = await self.service.execute('start', record.runtime_id)
                # Stopped runtimes pick up configuration when next started.
                return record
            finally:
                self.resources.changing.discard(user.user_id)

    def status(self):
        users = {u.user_id: u for u in self.resources.auth.list_users()}
        result = self.store.overview()
        result['runtimes'] = [
            {'id': r.runtime_id, 'username': users[r.owner_user_id].username,
             'pending': self.store.needs_projection(r), 'state': r.state.value}
            for r in self.service.registry.list() if r.owner_user_id in users
            and not users[r.owner_user_id].disabled
        ]
        return result

    def install(self, app, require_admin, audit):
        async def body(request):
            raw = bytearray()
            async for chunk in request.stream():
                raw.extend(chunk)
                if len(raw) > MAX_FILE * 1.5:
                    raise HTTPException(413, '配置文件超过大小限制')
            try:
                value = json.loads(raw)
                if not isinstance(value, dict):
                    raise ValueError()
                return value
            except (ValueError, UnicodeError):
                raise HTTPException(400, '配置必须是 JSON 对象') from None

        async def checked(function, *args):
            try:
                return await run_in_threadpool(function, *args)
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from None

        @app.get('/api/hub/finance-config')
        async def get_config(user=Depends(require_admin)):
            return await run_in_threadpool(self.status)

        @app.put('/api/hub/finance-config/connections/{kind}')
        async def save_connection(kind: str, request: Request, user=Depends(require_admin)):
            data = await body(request)
            revision = await checked(self.store.save_connection, kind, data.get('values'), data.get('enabled'), data.get('revision'))
            await audit(user, 'finance_config.connection.save', 'finance_config', kind, {'revision': revision})
            return {'revision': revision}

        @app.get('/api/hub/finance-config/files/{skill}/{relative:path}')
        async def get_file(skill: str, relative: str, user=Depends(require_admin)):
            content = await checked(self.store.get_file, skill, relative)
            return {'content': base64.b64encode(content).decode()}

        @app.put('/api/hub/finance-config/files/{skill}/{relative:path}')
        async def save_file(skill: str, relative: str, request: Request, user=Depends(require_admin)):
            data = await body(request)
            revision = await checked(self.store.save_file, skill, relative, data.get('content'), data.get('revision'))
            await audit(user, 'finance_config.file.save', 'finance_config', skill + '/' + relative, {'revision': revision})
            return {'revision': revision}

        @app.delete('/api/hub/finance-config/files/{skill}/{relative:path}')
        async def reset_file(skill: str, relative: str, request: Request, user=Depends(require_admin)):
            data = await body(request)
            revision = await checked(self.store.delete_file, skill, relative, data.get('revision'))
            await audit(user, 'finance_config.file.reset', 'finance_config', skill + '/' + relative, {'revision': revision})
            return {'revision': revision}

        @app.post('/api/hub/finance-config/apply')
        async def apply_config(user=Depends(require_admin)):
            results = []
            for record in await run_in_threadpool(self.service.registry.list):
                owner = await run_in_threadpool(self.resources.auth.get_user, record.owner_user_id)
                if owner is None or owner.disabled:
                    continue
                try:
                    record = await self.prepare(owner, record)
                    pending = await run_in_threadpool(self.store.needs_projection, record)
                    results.append({'id': record.runtime_id, 'pending': pending})
                except Exception:
                    # Never reflect process startup errors containing env values.
                    results.append({'id': record.runtime_id, 'pending': True, 'error': '应用失败，请检查该运行环境状态'})
            await audit(user, 'finance_config.apply', 'finance_config', 'shared', {'pending': sum(r['pending'] for r in results)})
            return {'items': results}
