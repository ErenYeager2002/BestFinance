"""Agent-facing client of the Hub's fixed, read-only voucher workflow."""
import asyncio
import json
import mimetypes
import os
import re
from datetime import date
from pathlib import Path
from time import monotonic
from typing import Literal
from urllib.parse import quote, unquote, urlsplit

import httpx
from agentscope.message import DataBlock, TextBlock, ToolResultState, URLSource
from agentscope.tool import ToolChunk

from ...runtime.tool_registry import tool_descriptor
from ...utils.http import is_loopback_url

_JOB_ID = re.compile(r"[a-f0-9]{32}")
_DELIVERY = re.compile(r"file:///__bestfinance_delivered__/[a-f0-9]{64}/([^/?#]+)")
_WAIT_SECONDS = 40


def _book(filename: str) -> str:
    from ...config.context import get_current_workspace_dir

    root = get_current_workspace_dir()
    if not root or not isinstance(filename, str):
        raise ValueError("缺少当前工作区或输入表名。")
    path = Path(filename)
    if (path.is_absolute() or path.suffix.lower() != ".xlsx" or ".." in path.parts
            or re.search(r"[:\\\x00-\x1f]", filename) or any(p.startswith(".") for p in path.parts)):
        raise ValueError("只接受本工作区内的 .xlsx 相对路径。")
    current = Path(root)
    for part in path.parts:
        current = current / part
        if current.is_symlink():
            raise ValueError("输入表不能使用符号链接。")
    if not current.is_file() or not current.resolve().is_relative_to(Path(root).resolve()):
        raise ValueError("当前工作区找不到指定输入表。")
    return path.as_posix()


def _payload(company, start, end, kind, action, replaces, bank_book, pending_book, agent_id):
    if not isinstance(company, str) or not re.fullmatch(r"[\w（）()· .&-]{1,128}", company) or not company.strip():
        raise ValueError("请提供账套对应的公司全称。")
    if kind not in ("personal", "corporate", "bid", "all") or action not in ("generate", "preview"):
        raise ValueError("请明确业务范围和制证操作。")
    try:
        if (not isinstance(start, str) or not isinstance(end, str)
                or date.fromisoformat(start).isoformat() != start
                or date.fromisoformat(end).isoformat() != end or start > end):
            raise ValueError
    except ValueError:
        raise ValueError("请使用 YYYY-MM-DD，开始日期不得晚于结束日期。") from None
    data = dict(company=company.strip(), start=start, end=end, kind=kind, action=action, agent_id=agent_id)
    if replaces:
        if action != "preview" or not isinstance(replaces, str) or not _JOB_ID.fullmatch(replaces):
            raise ValueError("重制只能预览，须提供有效的原任务编号。")
        data["replaces"] = replaces
    for key, value in (("bank_book", bank_book), ("pending_book", pending_book)):
        if value:
            data[key] = _book(value)
    return data


def _error(message):
    return ToolChunk(is_last=True, state=ToolResultState.ERROR, content=[TextBlock(text=message)])


def _receipt(result):
    blocks = []
    for entry in result.get("files") or []:
        name, url = entry["name"], entry["url"]
        match = _DELIVERY.fullmatch(url)
        if (not match or unquote(match[1]) != name or name in (".", "..")
                or re.search(r"[/\\\x00-\x1f]", name)):
            raise ValueError("附件地址与交付回执不符。")
        blocks.append(DataBlock(
            source=URLSource(url=url, media_type=mimetypes.guess_type(name)[0] or "application/octet-stream"),
            name=name,
        ))
    if result["status"] in ("queued", "running"):
        result["next_step"] = "任务仍在执行。仅传 job_id 续查，不要重新提交。"
    blocks.append(TextBlock(text=json.dumps(result, ensure_ascii=False)))
    failed = result["status"] in ("failed", "error", "cancelled")
    return ToolChunk(is_last=True, state=ToolResultState.ERROR if failed else ToolResultState.SUCCESS, content=blocks)


@tool_descriptor(
    requires_skills=("bid-payment-kingdee-import",),
    async_execution=True,
    tool_type="internal",
    policy_name="RunFinanceVoucher",
    ui_description="易快报录入金蝶模板（只读取数、查重与生成）",
    ui_icon="🧾",
)
async def run_finance_voucher(
    company: str = "",
    start: str = "",
    end: str = "",
    kind: Literal["personal", "corporate", "bid", "all"] = "personal",
    action: Literal["generate", "preview"] = "generate",
    bank_book: str = "",
    pending_book: str = "",
    replaces: str = "",
    job_id: str = "",
) -> ToolChunk:
    """易快报生成金蝶凭证引入模板的唯一入口。只读取数、查重，不导入金蝶。

    Args:
        company (str): 账套公司全称，提交时必填。
        start (str): 开始日期 YYYY-MM-DD，含当日。
        end (str): 结束日期 YYYY-MM-DD，含当日。
        kind (str): personal 日常及差旅，corporate 对公，bid 招投标，all 全部。
        action (str): generate 生成模板，preview 仅预览。
        bank_book (str): 用户指定的本次银行流水 .xlsx 工作区相对路径。
        pending_book (str): 用户指定的本次待引入表 .xlsx 工作区相对路径。
        replaces (str): 重制预览时指定原任务编号，不覆盖已记账凭证。
        job_id (str): 查询进度或恢复时仅传此编号，不重复生成。
    """
    from ...app.agent_context import peek_current_agent_id

    agent_id = peek_current_agent_id()
    endpoint = os.environ.get("QWENPAW_HUB_ENDPOINT", "").rstrip("/")
    token = os.environ.get("QWENPAW_RUNTIME_INTERNAL_TOKEN", "")
    runtime_id = os.environ.get("QWENPAW_HUB_RUNTIME_ID", "")
    try:
        origin = urlsplit(endpoint)
        if (not agent_id or not token or not runtime_id or not is_loopback_url(endpoint)
                or origin.scheme not in ("http", "https") or origin.username is not None
                or origin.query or origin.fragment or "\\" in endpoint):
            return _error("当前智能体无法连接制证服务。请检查平台配置，禁止改用脚本。")
        if job_id:
            if not isinstance(job_id, str) or not _JOB_ID.fullmatch(job_id):
                return _error("制证任务编号无效。")
            if any((company, start, end, bank_book, pending_book, replaces)):
                return _error("续查只传 job_id，不能同时提交新参数。")
        else:
            payload = _payload(company, start, end, kind, action, replaces, bank_book, pending_book, agent_id)
    except (OSError, ValueError) as exc:
        return _error(str(exc) if type(exc) is ValueError else "无法读取当前工作区的输入表。")

    url = endpoint + "/internal/finance-vouchers/" + quote(runtime_id, safe="")
    deadline = monotonic() + _WAIT_SECONDS
    try:
        async with httpx.AsyncClient(
            trust_env=False, follow_redirects=False, timeout=httpx.Timeout(15, connect=5),
            headers={"Authorization": "Bearer " + token},
        ) as client:
            while True:
                if job_id:
                    response = await client.get(url + "/" + job_id)
                else:
                    response = await client.post(url, json=payload)
                response.raise_for_status()
                result = response.json()
                if (not _JOB_ID.fullmatch(result["job_id"]) or (job_id and result["job_id"] != job_id)
                        or not isinstance(result["status"], str) or not result["status"]):
                    raise ValueError
                job_id = result["job_id"]
                if result["status"] not in ("queued", "running") or monotonic() >= deadline:
                    return _receipt(result)
                await asyncio.sleep(2)
    except (httpx.HTTPError, ValueError, TypeError, KeyError) as exc:
        status = f"（HTTP {exc.response.status_code}）" if isinstance(exc, httpx.HTTPStatusError) else ""
        followup = f"仅传 job_id={job_id} 续查。" if job_id else "请核查平台任务记录，勿重复提交。"
        return _error(f"制证服务未返回可验证的回执{status}。{followup}禁止自行制证。")
