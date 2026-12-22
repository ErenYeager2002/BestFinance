"""Only Hub registers validated releases. Chat runtimes never see this database."""
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile
import uuid

SKILL = "bid-payment-kingdee-import"


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def fingerprint(folder):
    h = hashlib.sha256()
    if folder.is_symlink() or not folder.is_dir():
        raise ValueError("制证版本目录无效")
    for file in sorted(folder.rglob("*")):
        if file.is_symlink() or not (file.is_dir() or file.is_file()):
            raise ValueError("版本中包含不安全路径")
        if file.is_file():
            h.update(file.relative_to(folder).as_posix().encode() + b"\0")
            h.update(hashlib.sha256(file.read_bytes()).digest())
    return h.hexdigest()


class FinanceStore:
    def __init__(self, root):
        self.root = Path(root) / "finance-guard"
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.packages = self.root / "releases"
        self.packages.mkdir(mode=0o700, exist_ok=True)
        with self.db() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS releases(
                digest TEXT PRIMARY KEY,skill TEXT,version TEXT,active INTEGER,created_at TEXT);
            CREATE UNIQUE INDEX IF NOT EXISTS one_live ON releases(skill) WHERE active=1;
            CREATE TABLE IF NOT EXISTS jobs(
                job_id TEXT PRIMARY KEY,user_id TEXT,runtime_id TEXT,digest TEXT,version TEXT,
                args TEXT,status TEXT,result TEXT,created_at TEXT,updated_at TEXT);
            CREATE INDEX IF NOT EXISTS running ON jobs(user_id,status);
            CREATE TABLE IF NOT EXISTS issues(
                id INTEGER PRIMARY KEY,job_id TEXT,user_id TEXT,skill TEXT,version TEXT,
                kind TEXT,message TEXT,status TEXT,created_at TEXT,updated_at TEXT);
            CREATE TABLE IF NOT EXISTS events(
                id INTEGER PRIMARY KEY,actor TEXT,event TEXT,target TEXT,created_at TEXT);
            """)

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.root / "control.sqlite", timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def release_path(self, digest):
        if not re.fullmatch("[a-f0-9]{64}", digest):
            raise ValueError("版本无效")
        folder = self.packages / digest
        if fingerprint(folder) != digest:
            raise ValueError("版本完整性检查未通过")
        return folder

    def register_checked(self, folder, version):
        """Deployment-only API. Never exposed as a chat or HTTP upload action."""
        if not re.fullmatch(r"\d+\.\d+\.\d+", version):
            raise ValueError("版本号无效")
        for f in ("scripts/vouchers.py", "scripts/personal_validation.py",
                  "scripts/kingdee_api.py", "scripts/approved_job.py", "SKILL.md"):
            if not (folder / f).is_file():
                raise ValueError("版本文件不全")
        digest = fingerprint(folder)
        target = self.packages / digest
        if not target.exists():
            with tempfile.TemporaryDirectory(dir=self.packages) as tmp:
                candidate = Path(tmp) / "candidate"
                shutil.copytree(folder, candidate)
                if fingerprint(candidate) != digest:
                    raise ValueError("校验时版本发生变化")
                for file in candidate.rglob("*"):
                    file.chmod(0o500 if file.is_dir() else 0o400)
                candidate.rename(target)
                target.chmod(0o500)
        self.release_path(digest)
        with self.db() as db:
            db.execute("INSERT OR IGNORE INTO releases VALUES(?,?,?,0,?)",
                       (digest, SKILL, version, now()))
        return digest

    def releases(self):
        with self.db() as db:
            return [dict(r, active=bool(r["active"])) for r in
                    db.execute("SELECT * FROM releases ORDER BY created_at DESC")]

    def activate(self, digest, actor_id, expected_active_digest=None):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            prev = db.execute("SELECT digest FROM releases WHERE active=1").fetchone()
            if (prev[0] if prev else None) != expected_active_digest:
                raise ValueError("当前版本已更新")
            row = db.execute("SELECT * FROM releases WHERE digest=?", (digest,)).fetchone()
            if not row:
                raise ValueError("未登记的版本")
            self.release_path(digest)
            db.execute("UPDATE releases SET active=0 WHERE active=1")
            db.execute("UPDATE releases SET active=1 WHERE digest=?", (digest,))
            db.execute("INSERT INTO events VALUES(NULL,?,?,?,?)", (actor_id, "activate", digest, now()))
            return dict(row, active=True)

    def list_issues(self, limit=200):
        with self.db() as db:
            return [dict(r) for r in db.execute(
                "SELECT * FROM issues ORDER BY id DESC LIMIT ?", (limit,))]

    def set_issue_status(self, issue_id, status, actor_id):
        if status not in ("open", "resolved"):
            raise ValueError("状态无效")
        with self.db() as db:
            if not db.execute("UPDATE issues SET status=?,updated_at=? WHERE id=?",
                              (status, now(), issue_id)).rowcount:
                raise ValueError("问题不存在")
            db.execute("INSERT INTO events VALUES(NULL,?,?,?,?)", (actor_id, status, issue_id, now()))
            return dict(db.execute("SELECT * FROM issues WHERE id=?", (issue_id,)).fetchone())

    def begin(self, user, runtime, args):
        payload = json.dumps(args, sort_keys=True, ensure_ascii=False)
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            release = db.execute("SELECT * FROM releases WHERE active=1").fetchone()
            if not release:
                raise ValueError("未发布制证版本")
            if args.get("replaces"):
                old = db.execute("SELECT * FROM jobs WHERE job_id=? AND user_id=? AND runtime_id=?",
                                 (args["replaces"], user, runtime)).fetchone()
                if (not old or old["status"] not in ("completed", "review") or
                        args["action"] != "preview" or any(args[k] != json.loads(old["args"])[k]
                        for k in ("agent_id", "company", "start", "end", "kind"))):
                    raise ValueError("重制只支持原账套、原期间和原范围的预览")
            prior = db.execute("SELECT * FROM jobs WHERE user_id=? AND status='running'", (user,)).fetchone()
            if prior:
                if prior["args"] == payload and prior["runtime_id"] == runtime:
                    return dict(prior), False
                raise ValueError("该账号已有制证任务正在执行")
            job_id = uuid.uuid4().hex
            stamp = now()
            db.execute("INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?,?,?)",
                       (job_id, user, runtime, release["digest"], release["version"], payload,
                        "running", "{}", stamp, stamp))
            return dict(db.execute("SELECT * FROM jobs WHERE job_id=?", (job_id,)).fetchone()), True

    def finish(self, job, status, message, files=(), counts=None, issues=()):
        result = dict(message=message, files=list(files), counts=counts or {}, issues=list(issues))
        with self.db() as db:
            stamp = now()
            if not db.execute("UPDATE jobs SET status=?,result=?,updated_at=? WHERE job_id=? AND status='running'",
                              (status, json.dumps(result, ensure_ascii=False), stamp, job["job_id"])).rowcount:
                return
            for item in issues:
                db.execute("INSERT INTO issues VALUES(NULL,?,?,?,?,?,?,'open',?,?)",
                           (job["job_id"], job["user_id"], SKILL, job["version"],
                            item["kind"], item["message"], stamp, stamp))

    def receipt(self, user, runtime, job_id):
        with self.db() as db:
            r = db.execute("SELECT * FROM jobs WHERE job_id=? AND user_id=? AND runtime_id=?",
                           (job_id, user, runtime)).fetchone()
            if not r:
                raise ValueError("任务不存在")
            return dict(job_id=r["job_id"], version=r["version"], digest=r["digest"],
                        status=r["status"], **json.loads(r["result"]))

    def recover(self):
        with self.db() as db:
            jobs = db.execute("SELECT * FROM jobs WHERE status='running'").fetchall()
        for job in jobs:
            msg = "服务重启，任务中断，请核查原任务，未自动重跑。"
            self.finish(job, "failed", msg, issues=[dict(kind="interrupted", message=msg)])

    def forget_user(self, user_id):
        with self.db() as db:
            db.execute("DELETE FROM issues WHERE user_id=?", (user_id,))
            db.execute("DELETE FROM jobs WHERE user_id=?", (user_id,))

    def blocked_delivery(self, user_id):
        with self.db() as db:
            stamp = now()
            version = db.execute("SELECT version FROM releases WHERE active=1").fetchone()
            db.execute("INSERT INTO issues VALUES(NULL,?,?,?,?,?,?,'open',?,?)",
                       (uuid.uuid4().hex, user_id, SKILL, version[0] if version else "-",
                        "manual_delivery", "拦截未通过制证流程的个人报销模板。", stamp, stamp))
