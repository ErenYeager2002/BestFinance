"""Hub-owned voucher execution. Chat may submit a range, never code or accounting overrides."""
import asyncio
from datetime import date
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from typing import Literal
from urllib.parse import quote

from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator
from starlette.concurrency import run_in_threadpool

from .deliveries import owner_directory, commit_delivery
from .finance_store import FinanceStore, SKILL


class VoucherRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    company: str = Field(pattern=r"^[\w（）()· .&-]{1,128}$")
    agent_id: str = Field(pattern=r"^[\w-][\w.-]{0,127}$")
    start: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    end: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    kind: Literal["personal", "corporate", "bid", "all"]
    action: Literal["generate", "preview"]
    replaces: str = Field(default="", pattern=r"^[a-f0-9]{32}$")
    bank_book: str = Field(default="", max_length=1024)
    pending_book: str = Field(default="", max_length=1024)

    @model_validator(mode="after")
    def validate_range(self):
        if not self.company.strip() or date.fromisoformat(self.start) > date.fromisoformat(self.end):
            raise ValueError("公司或取数日期不正确")
        if self.replaces and self.action != "preview":
            raise ValueError("重制先预览")
        for name in (self.bank_book, self.pending_book):
            if name and (re.search(r"[\\:\x00-\x1f]", name) or not name.lower().endswith(".xlsx")
                         or any(not p or p.startswith(".") for p in name.split("/"))):
                raise ValueError("无效的工作区相对路径")
        return self


def read_scoped(root, rel, limit):
    """Open by directory descriptor. Never follow links in a writable workspace."""
    parts = Path(rel).parts
    if not parts or Path(rel).is_absolute() or ".." in parts:
        raise ValueError("非法输入路径")
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in parts[:-1]:
            child = os.open(part, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
        with os.fdopen(os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd), "rb") as f:
            info = os.fstat(f.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > limit or info.st_nlink > 1:
                raise ValueError("输入文件无效")
            data = f.read(limit + 1)
            if len(data) > limit:
                raise ValueError("输入超过平台上限")
            return data
    finally:
        os.close(fd)


def check_access(working, agent):
    profiles = json.loads(read_scoped(working, "config.json", 8 << 20))["agents"]["profiles"]
    if agent not in profiles or not profiles[agent].get("enabled", True):
        raise ValueError("该智能体未启用")
    prefix = Path("workspaces") / agent
    skills = json.loads(read_scoped(working, prefix / "skill.json", 8 << 20))["skills"]
    skill = skills.get(SKILL, {})
    if skill.get("enabled") is not True or not set(skill.get("channels", ["all"])).intersection({"all","console"}):
        raise ValueError("当前智能体未启用制证技能")
    read_scoped(working, prefix / "skills" / SKILL / "SKILL.md", 4 << 20)


def command(package, folder, config, profile, verify=False):
    args = ["/usr/bin/bwrap", "--die-with-parent", "--new-session", "--unshare-user",
            "--unshare-pid", "--unshare-ipc", "--unshare-uts", "--cap-drop", "ALL", "--tmpfs", "/"]
    for path in dict.fromkeys(("/usr", "/bin", "/lib", "/lib64", sys.base_prefix, sys.prefix,
                               "/etc/hosts", "/etc/nsswitch.conf", "/etc/ssl/certs", "/etc/resolv.conf",
                               "/etc/fonts", "/etc/localtime")):
        if Path(path).exists():
            args += ["--ro-bind", path, path]
    args += ["--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp", "--dir", "/tmp/user",
             "--ro-bind", str(package), "/approved"]
    if profile.is_dir():
        for name in ("corporate-rules.json", "personal-fixed-rules.json"):
            if (profile / name).is_file():
                args += ["--ro-bind", str(profile / name), "/approved/references/" + name]
    args += ["--tmpfs", "/approved/profiles"]
    if verify:
        args += ["--unshare-net", "--ro-bind", str(folder), "/job"]
    else:
        args += ["--bind", str(folder), "/job", "--ro-bind", str(config), "/config"]
    return args + ["--chdir", "/job", "--", sys.executable, "-I", "-B", "-c",
        "import sys,runpy;sys.path.insert(0,'/approved/scripts');"
        "runpy.run_path('/approved/scripts/approved_job.py',run_name='__main__')",
        "verify" if verify else "generate"]


def run_worker(package, folder, config, profile, verify):
    env = dict(HOME="/tmp/user", LANG="C.UTF-8", PATH="/usr/bin:/bin", TZ="Asia/Shanghai",
               KINGDEE_CLIENT_FILE="/approved/scripts/kingdee_api.py",
               VOUCHER_EVIDENCE_FILE="/job/evidence.json")
    run = subprocess.run(command(package, folder, config, profile, verify),
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.PIPE, timeout=1800, env=env, close_fds=True)
    if run.returncode:
        # Do not forward upstream responses, credentials or paths to the model.
        trace = run.stderr.decode("utf8", "replace").splitlines()
        error = next((line.split(":")[0] for line in reversed(trace)
                      if re.match(r"^[a-zA-Z_.]{2,64}:", line)), "worker")
        (folder / "failure.json").write_text(json.dumps({
            "verify": verify, "exit": run.returncode, "type": error,
            "stack": re.findall(r'File "/approved/scripts/([\w.]+)", line (\d+)', "\n".join(trace))[-6:],
        }))
        if not verify and run.returncode == 2 and list(folder.glob("out/*/审核明细.json")):
            return False
        raise ValueError("工作进程未通过")
    return True


def deliver(owner, folder, data, job, success):
    (report_file,) = folder.glob("out/*/审核明细.json")
    report = json.loads(report_file.read_text(encoding="utf-8"))
    if success != (report["source_complete"] is True) or (not success and report["issued"]):
        raise ValueError("取数状态与产物冲突")
    files = []
    issues = []
    if not success:
        issues.append(dict(kind="incomplete_source", message="取数不完整，未签发凭证，请检查本账号易快报和金蝶连接及账套。"))
    for kind, count in report["counts"].items():
        if re.fullmatch("[a-z_]{2,60}", kind):
            codes = sorted({code for item in report["findings"] if item["kind"] == kind
                            for code in re.findall(r"[A-Z]\d{6,14}", str(item.get("code")))})
            issues.append(dict(kind=kind, message=f"{count} 项，见该任务凭证审核。" + " ".join(codes[:12])))
    preview = data["action"] == "preview"
    names = ["凭证审核.html"]
    if report["issued"]:
        names.insert(0, "凭证引入.xlsx")
    for name in names:
        path = report_file.parent / name
        if path.is_symlink() or not path.is_file():
            raise ValueError("未生成有效凭证")
        label = ("仅预览_" if preview else "") + data["start"] + "_" + data["end"] + "_" + job["job_id"][:8] + "_" + name
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        commit_delivery(path, owner, digest, label)
        files.append(dict(name=label, url="file:///__bestfinance_delivered__/" + digest + "/" + quote(label)))
    counts = dict(documents=report["source_document_count"], vouchers=len(report["issued"]),
                  lines=sum(v["lines"] for v in report["issued"]), statuses=report["statuses"],
                  findings=report["counts"])
    return files, counts, issues


def process(store, hub_root, working, job, size_limit):
    phase = "version"
    try:
        data = json.loads(job["args"])
        package = store.release_path(job["digest"])
        profile = package / "profiles" / job["runtime_id"] / data["agent_id"]
        owner = owner_directory(hub_root, job["user_id"])
        area = owner / ".finance"
        folder = area / job["job_id"]
        folder.mkdir(mode=0o700, parents=True, exist_ok=False)
        phase = "input"
        check_access(working, data["agent_id"])
        (folder / "request.json").write_text(job["args"], encoding="utf-8")
        evidence = area / "reviewed" / data["agent_id"] / "evidence.json"
        recorded = profile / "evidence.sha256"
        trusted = evidence.read_bytes() if recorded.exists() else b"{}"
        if recorded.exists() and hashlib.sha256(trusted).hexdigest() != recorded.read_text():
            raise ValueError("核验证据与授权版本不符")
        (folder / "evidence.json").write_bytes(trusted)
        for sub in ("pending", "bank"):
            directory = folder / sub
            directory.mkdir()
            if data.get(sub + "_book"):
                rel = Path("workspaces") / data["agent_id"] / data[sub + "_book"]
                (directory / "current.xlsx").write_bytes(read_scoped(working, rel, size_limit))
        # The legacy register and outstanding books were captured before making chat mounts read-only.
        if (area / "outstanding").exists():
            for existing in (area / "outstanding").glob("*.xlsx"):
                shutil.copyfile(existing, folder / "pending" / existing.name)
        control = folder / ".voucher-control"
        control.mkdir()
        ledger = area / "generated.sqlite"
        if ledger.exists():
            shutil.copyfile(ledger, control / ledger.name)
        phase = "connection"
        with tempfile.TemporaryDirectory(dir=area) as tmp:
            conf = Path(tmp)
            for name in ("ekuaibao.local.json", "kingdee.local.json"):
                raw = read_scoped(working, Path(".config/finance") / name, 1 << 20)
                (conf / name).write_bytes(raw)
            phase = "generation"
            success = run_worker(package, folder, conf, profile, False)
        phase = "validation"
        if success:
            run_worker(package, folder, None, profile, True)
        store.release_path(job["digest"])
        check_access(working, data["agent_id"])
        phase = "delivery"
        files, counts, issues = deliver(owner, folder, data, job, success)
        if counts["vouchers"] and data["action"] == "generate":
            # Publish only after independent workbook verification. One writer per owner.
            next_file = area / (job["job_id"] + ".sqlite")
            shutil.copyfile(control / ledger.name, next_file)
            os.replace(next_file, ledger)
        note = ("预览完成，未登记凭证号。" if data["action"] == "preview" else "核验完成，未导入金蝶。")
        if not success:
            note = "取数不完整，未生成模板，请检查审核报告。"
        elif not counts["vouchers"]:
            note = "本次未生成凭证，请检查原单去向及查重结果。"
        elif issues:
            note += "有待核项目，详见审核报告。"
        store.finish(job, "review" if issues else "completed", note, files, counts, issues)
    except Exception as exc:
        label = {"version": "发布版本校验", "input": "输入材料与技能授权检查", "connection": "账号连接读取",
                 "generation": "取数或制证", "validation": "独立复核", "delivery": "附件登记"}[phase]
        message = f"{label}失败（{type(exc).__name__}），未签发新回执，请管理员按任务号核查。"
        store.finish(job, "failed", message, issues=[dict(kind=phase, message=message)])


def install_finance_runner(app, service, runtime_owner, deletion):
    store = FinanceStore(service.root_dir)
    store.recover()
    tasks = set()

    async def execute(work, job, limit):
        try:
            await run_in_threadpool(process, store, service.root_dir, work, job, limit)
        finally:
            deletion.end_request(job["user_id"])

    @app.post("/internal/finance-vouchers/{runtime_id}", include_in_schema=False)
    async def generate(runtime_id: str, body: VoucherRequest, request: Request):
        user = await run_in_threadpool(runtime_owner, runtime_id, request.headers.get("authorization", ""))
        deletion.begin_request(user.user_id)
        scheduled = False
        try:
            record = service.get(runtime_id)
            if record.owner_user_id != user.user_id or not re.fullmatch(r"[\w-]+", runtime_id):
                raise HTTPException(403, "账号不匹配")
            await run_in_threadpool(check_access, record.working_dir, body.agent_id)
            limit = app.state.hub_config.control_plane.proxy.max_request_size_bytes
            job, fresh = await run_in_threadpool(store.begin, user.user_id, runtime_id, body.model_dump())
            if fresh:
                task = asyncio.create_task(execute(record.working_dir, job, limit))
                tasks.add(task)
                task.add_done_callback(tasks.discard)
                scheduled = True
            return await run_in_threadpool(store.receipt, user.user_id, runtime_id, job["job_id"])
        except (ValueError, KeyError, OSError):
            raise HTTPException(409, "请核对技能授权、在途任务或原任务范围。") from None
        finally:
            if not scheduled:
                deletion.end_request(user.user_id)

    @app.get("/internal/finance-vouchers/{runtime_id}/{job_id}", include_in_schema=False)
    async def read(runtime_id: str, job_id: str, request: Request):
        user = await run_in_threadpool(runtime_owner, runtime_id, request.headers.get("authorization", ""))
        try:
            return await run_in_threadpool(store.receipt, user.user_id, runtime_id, job_id)
        except ValueError:
            raise HTTPException(404, "未找到制证任务") from None

    return store
