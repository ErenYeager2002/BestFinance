"""Durable receipts for side-effecting tools in a personal console conversation."""
from __future__ import annotations

import asyncio
from contextlib import closing, contextmanager
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
import shlex
import sqlite3
from urllib.parse import unquote, urlsplit
from uuid import uuid4

from agentscope.message import TextBlock
from agentscope.tool import ToolResponse

from .message_convert import _get_last_user_text, _request_input_to_msgs


_READ_ONLY = frozenset({
    "read_file", "glob_search", "grep_search", "ast_search", "view_image",
    "view_video", "get_current_time", "get_token_usage", "web_search", "web_fetch",
})
_CONTINUE = re.compile(r"(?:继续(?:吧|执行|任务|上次任务)?|接着做|恢复(?:任务|上次任务)?|resume|continue)[。！! ]*", re.I)
_RESOLVE = re.compile(r"核实步骤\s+([0-9a-f]{12})\s+(已完成|未执行)\s+(.{1,250})", re.S)
_RESUME_ID = re.compile(r"恢复任务\s+([0-9a-f]{32})")


def _known_read(call):
    if call.name in _READ_ONLY or call.name == "Skill":
        return True
    if call.name != "execute_shell_command":
        return False
    args = call.input
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except ValueError:
            return False
    command = args.get("command", "") if isinstance(args, dict) else ""
    if not isinstance(command, str) or re.search(r"[\n\r;&|<>$\\`{}()]", command):
        return False
    try:
        words = shlex.split(command)
    except ValueError:
        return False
    return bool(words and words[0] in {"ls","pwd","cat","head","tail","wc","sha256sum","stat","realpath"}
                and all(not word.startswith("--") or word == "--" for word in words[1:]))


def _pack(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _hash(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _file_digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def receipt_path(workspace, user, session):
    return Path(workspace) / "sessions" / ".step-receipts" / (_hash(_pack([user, session])) + ".sqlite3")


def _attachments(ctx, msgs):
    from ..constant import WORKING_DIR

    roots = (Path(WORKING_DIR).resolve(), Path(ctx.workspace_dir).resolve())
    result = []
    for msg in msgs[-1:]:
        for part in msg.content if isinstance(msg.content, list) else []:
            url = getattr(getattr(part, "source", None), "url", None)
            if not url:
                continue
            parsed = urlsplit(str(url))
            item = {"name": getattr(part, "name", None), "ref": _hash(str(url))}
            if parsed.scheme in ("", "file") and not parsed.netloc:
                path = Path(unquote(parsed.path)).resolve()
                if path.is_relative_to(roots[0]) or path.is_relative_to(roots[1]):
                    item["path"] = str(path)
                    item["sha256"] = _file_digest(path) if path.is_file() else None
            result.append(item)
    return result


@dataclass
class Step:
    key: str
    scope: str
    path: str = ""
    expected: str = ""
    business_key: bool = False

    @classmethod
    def from_call(cls, name, arguments):
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments)
            except ValueError:
                pass
        args = arguments if isinstance(arguments, dict) else {}
        key = _hash(_pack([name, arguments]))
        resource = args.get("file_path")
        if name not in {"write_file", "edit_file", "append_file", "send_file_to_user"} or not isinstance(resource, str):
            identifiers = {
                k: args[k] for k in ("account_id", "book_id", "tenant_id", "idempotency_key",
                                     "operation_id", "document_id", "document", "voucher_id", "order_id")
                if isinstance(args.get(k), (str, int))
            }
            business_key = any(k in identifiers for k in ("idempotency_key","operation_id","document_id","document","voucher_id","order_id"))
            return cls(key, name + ":" + _hash(_pack(identifiers)) if identifiers else name, business_key=business_key)
        from ..agents.tools.file_io import _get_encoding_for_file, _resolve_file_path
        path = str(Path(_resolve_file_path(resource)).resolve())
        key = _hash(_pack([name, dict(args, file_path=path)]))
        expected = ""
        if name == "write_file" and isinstance(args.get("content"), str):
            expected = hashlib.sha256(args["content"].encode(_get_encoding_for_file(path))).hexdigest()
        return cls(key, ("deliver:" if name == "send_file_to_user" else "file:") + path, path, expected)


class StepReceipts:
    def __init__(self, db, text, attachments, skill):
        self.db = Path(db)
        self.task = uuid4().hex
        self.attempt = uuid4().hex
        self.text = text
        self.attachments = attachments
        self.skill = skill
        self.signature = _hash(_pack([text, attachments, skill]))
        self.recovering = False
        self.has_steps = False
        self.recorded = False
        self.material_change = ""

    @contextmanager
    def transaction(self):
        self.db.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        with closing(sqlite3.connect(self.db, timeout=10)) as conn, conn:
            conn.row_factory = sqlite3.Row
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("""CREATE TABLE IF NOT EXISTS tasks (
                id TEXT PRIMARY KEY, signature TEXT, prompt TEXT, inputs TEXT, skill TEXT, finished INTEGER DEFAULT 0)""")
            conn.execute("""CREATE TABLE IF NOT EXISTS steps (
                id TEXT PRIMARY KEY, task TEXT, attempt TEXT, call_id TEXT, name TEXT, op_key TEXT, scope TEXT,
                path TEXT, expected TEXT, state TEXT, evidence TEXT DEFAULT '', UNIQUE(task,attempt,call_id))""")
            yield conn

    def recover(self):
        resolution = _RESOLVE.fullmatch(self.text.strip())
        selected = _RESUME_ID.fullmatch(self.text.strip())
        if not self.db.exists():
            if resolution or selected:
                self.material_change = "本对话没有对应的任务回执。请核对编号。"
            return self.material_change
        explicit = resolution or selected or (_CONTINUE.fullmatch(self.text.strip()) and not self.attachments)
        with self.transaction() as db:
            if resolution:
                last = db.execute("SELECT tasks.* FROM tasks JOIN steps ON steps.task=tasks.id WHERE steps.id=?",
                                  (resolution[1],)).fetchone()
            elif selected:
                last = db.execute("SELECT * FROM tasks WHERE id=?", (selected[1],)).fetchone()
            else:
                last = db.execute("SELECT * FROM tasks ORDER BY rowid DESC LIMIT 1").fetchone()
            if (not last or last["finished"]) and (resolution or selected):
                self.material_change = "本对话没有此编号对应的未完成任务。"
                return self.material_change
            if not last or last["finished"] or (not explicit and last["signature"] != self.signature):
                return ""
            self.recovering = True
            self.recorded = True
            self.task = last["id"]
            self.skill = json.loads(last["skill"])
            for item in json.loads(last["inputs"]):
                if item.get("sha256") and item.get("path"):
                    try:
                        actual = _file_digest(Path(item["path"]))
                        intact = actual == item["sha256"] or db.execute(
                            "SELECT 1 FROM steps WHERE task=? AND path=? AND expected=? AND state!='cleared'",
                            (self.task, item["path"], actual),
                        ).fetchone() is not None
                    except OSError:
                        intact = False
                    if not intact:
                        self.material_change = "原任务附件已更换或无法读取：" + Path(item["path"]).name
                        break
            if resolution:
                state = "done" if resolution[2] == "已完成" else "cleared"
                db.execute("UPDATE steps SET state=?,evidence=? WHERE task=? AND id=? AND state='uncertain'",
                           (state, "人工核对：" + resolution[3], self.task, resolution[1]))
            steps = db.execute("SELECT * FROM steps WHERE task=? ORDER BY rowid", (self.task,)).fetchall()
            self.has_steps = bool(steps)
            lines = []
            for row in steps:
                state = row["state"]
                if state == "uncertain" and row["expected"] and self._matches(row):
                    state = "done"
                    db.execute("UPDATE steps SET state='done', evidence=? WHERE id=?", ("输出文件 SHA256 已核对", row["id"]))
                label = {"done": "工具已完成", "uncertain": "已发起，结果待核对", "cleared": "核实未执行"}[state]
                lines.append(f'{row["id"]} {row["name"]} {Path(row["path"]).name} {label} {row["evidence"]}')
        return ("本对话任务 " + self.task + " 中断。原请求：" + last["prompt"] + "\n原材料：" + last["inputs"] +
                "\n使用技能：" + last["skill"] + "\n历史步骤（工具完成不等于业务验收通过）：\n" +
                "\n".join(lines) + "\n" + self.material_change + "\n从未完成步骤继续。遇到不确定的写入先核对原文件或下游操作号；"
                "不能确认时列出该步骤编号，继续可独立开展的工作。")

    @staticmethod
    def _matches(row):
        path = Path(row["path"])
        try:
            return path.is_file() and _file_digest(path) == row["expected"]
        except OSError:
            return False

    def begin(self, call):
        if self.material_change:
            return None, ToolResponse(id=call.id, state="error", content=[TextBlock(text=self.material_change)])
        step = Step.from_call(call.name, call.input)
        with self.transaction() as db:
            db.execute("INSERT OR IGNORE INTO tasks(id,signature,prompt,inputs,skill) VALUES (?,?,?,?,?)",
                       (self.task, self.signature, self.text, _pack(self.attachments), _pack(self.skill)))
            self.has_steps = True
            self.recorded = True
            row = db.execute("""SELECT * FROM steps WHERE task=? AND state!='cleared'
                AND ((? AND scope=?) OR (attempt=? AND (call_id=? OR (op_key=? AND state='uncertain')))
                     OR (attempt!=? AND (op_key=? OR (scope=? AND state='uncertain'))))
                ORDER BY (state='uncertain') DESC,rowid DESC LIMIT 1""",
                (self.task,step.business_key,step.scope,self.attempt,str(call.id),step.key,self.attempt,step.key,step.scope)).fetchone()
            if row:
                if row["state"] == "done":
                    if step.business_key and row["op_key"] != step.key:
                        return None, ToolResponse(id=call.id,state="error",content=[TextBlock(text=(
                            f'该单据的步骤 {row["id"]} 已完成，本次参数有变化，已暂停重复提交。请核对原业务回执。'))])
                    return None, ToolResponse(id=call.id,content=[TextBlock(text=f'步骤 {row["id"]} 已完成，已复用执行回执。{row["evidence"]}')])
                return None, ToolResponse(id=call.id,state="error", content=[TextBlock(text=(
                    f'步骤 {row["id"]} 已发起但结果尚未确认，未重复执行。请查询文件或下游操作号。'
                    '如已人工核清，可在本对话发送“核实步骤 编号 已完成/未执行 核对依据”。'))])
            uid = uuid4().hex[:12]
            db.execute("""INSERT INTO steps(id,task,attempt,call_id,name,op_key,scope,path,expected,state)
                          VALUES(?,?,?,?,?,?,?,?,?,'uncertain')""",
                       (uid,self.task,self.attempt,str(call.id),call.name,step.key,step.scope,step.path,step.expected))
            return uid, None

    def acknowledge(self, uid, result):
        meta = getattr(result, "metadata", {}) or {}
        # Store explicit identifiers only. Shell output can contain full business documents.
        keys = ("artifact_id","delivery_id","operation_id","transaction_id","sha256","receipt_id")
        receipt = {k:str(meta[k])[:200] for k in keys if isinstance(meta.get(k),(str,int))}
        for part in result.content:
            url = str(getattr(getattr(part, "source", None), "url", ""))
            if re.fullmatch(r"file:///__bestfinance_delivered__/[a-f0-9]{64}/[^/?#]+", url):
                receipt["artifact"] = url
        with self.transaction() as db:
            db.execute("UPDATE steps SET state='done',evidence=? WHERE id=? AND task=?",
                       (_pack(receipt) if receipt else "",uid,self.task))

    def record_skill(self, info):
        # Skill reads have no business side effect. They still identify the code behind a task.
        with self.transaction() as db:
            row = db.execute("SELECT skill FROM tasks WHERE id=?", (self.task,)).fetchone()
            previous = json.loads(row[0]) if row else self.skill
            entries = list(previous.get("revisions", []))
            if previous.get("name"):
                entries.append({"name": previous["name"], "revision": previous.get("revision","")})
            if info not in entries:
                entries.append(info)
            self.skill = {"revisions": entries}
            db.execute("""INSERT INTO tasks(id,signature,prompt,inputs,skill) VALUES (?,?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET skill=excluded.skill""",
                (self.task,self.signature,self.text,_pack(self.attachments),_pack(self.skill)))
            self.recorded = True

    def finish(self):
        if self.recorded and not self.material_change:
            with self.transaction() as db:
                db.execute("""UPDATE tasks SET finished=1 WHERE id=? AND NOT EXISTS (
                    SELECT 1 FROM steps WHERE task=? AND state='uncertain')""", (self.task,self.task))

    async def acting(self, call, next_handler):
        if _known_read(call):
            async for item in next_handler(call):
                if call.name == "Skill" and isinstance(item, ToolResponse) and item.state == "success":
                    from ..agents.skill_system.revision import invoked_revision
                    info = invoked_revision(call,item)
                    if info:
                        await asyncio.to_thread(self.record_skill,info)
                yield item
            return
        uid, prior = await asyncio.to_thread(self.begin, call)
        if prior is not None:
            yield prior
            return
        async for item in next_handler(call):
            if isinstance(item, ToolResponse) and item.state == "success":
                await asyncio.to_thread(self.acknowledge, uid, item)
            yield item


async def attach_step_receipts(ctx):
    if not ctx.workspace_dir or getattr(ctx.request, "channel", None) != "console":
        return
    db = receipt_path(ctx.workspace_dir, getattr(ctx.request, "user_id", ""), ctx.session_id)
    msgs = _request_input_to_msgs(ctx.request.input)
    text = _get_last_user_text(msgs) or ""
    journal = StepReceipts(db, text, await asyncio.to_thread(_attachments, ctx, msgs), ctx.extras.get("invoked_skill") or {})
    note = await asyncio.to_thread(journal.recover)
    if note:
        ctx.inject_context(note, source="tool_step_receipts")
    if not journal.recovering and journal.skill.get("name"):
        await asyncio.to_thread(journal.record_skill, journal.skill)
    ctx.agent._step_receipts = journal
