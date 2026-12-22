"""Read-only, owner-scoped Token statistics for the Hub statistics page."""
from __future__ import annotations

import json
from datetime import date

from fastapi import Depends, HTTPException
from starlette.concurrency import run_in_threadpool

from ..token_usage.manager import TokenUsageRecord
from .official_pricing import OfficialPricing


def read_records(registry, users, start_date, end_date):
    names = {u.user_id: u.username for u in users}
    result = []
    for runtime in registry.list():
        if runtime.owner_user_id not in names:
            continue
        path = runtime.working_dir / "token_usage.json"
        if not path.exists():
            continue
        if path.is_symlink():
            raise HTTPException(503, "用量文件路径异常")
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            for day, entries in data.items():
                if not start_date <= day <= end_date:
                    continue
                for key, entry in entries.items():
                    model = entry.get("model_name") or (
                        key.rsplit("\x1f", 1)[-1] if "\x1f" in key
                        else key.split(":", 1)[-1]
                    )
                    record = TokenUsageRecord(
                        **{**entry, "date": day, "model": model},
                    ).model_dump()
                    result.append({
                        **record, "user_id": runtime.owner_user_id,
                        "username": names[runtime.owner_user_id],
                    })
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            raise HTTPException(503, "用量记录读取失败，请稍后重试") from exc
    return result


def install_token_usage_routes(app, require_user, registry, auth, cache_dir):
    pricing = OfficialPricing(cache_dir)

    @app.get("/api/hub/token-usage/report")
    async def report(
        start_date: date, end_date: date, user_id: str = "",
        user=Depends(require_user),
    ):
        target = user_id or user.user_id
        if not user.is_admin and target != user.user_id:
            raise HTTPException(403, "只能查看自己的 Token 统计")
        if start_date > end_date or (end_date - start_date).days >= 365:
            raise HTTPException(422, "请选择一年以内的有效日期范围")
        available = await run_in_threadpool(auth.list_users) if user.is_admin else [user]
        selected = available if target == "all" else [u for u in available if u.user_id == target]
        if not selected:
            raise HTTPException(404, "用户不存在")
        records = await run_in_threadpool(
            read_records, registry, selected, start_date.isoformat(), end_date.isoformat(),
        )
        return {
            "viewer_id": user.user_id, "is_admin": user.is_admin,
            "users": [{"user_id": u.user_id, "username": u.username} for u in available],
            "records": await pricing.attach(records),
        }
