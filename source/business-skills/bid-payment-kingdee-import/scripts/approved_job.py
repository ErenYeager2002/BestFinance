"""Trusted package entry point. Its only input is a Hub-prepared job directory."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import shutil
import sys

from voucher_workbook import read_book
from personal_validation import validate_personal
import vouchers


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def execute(data, root):
    conf = Path.home() / ".config/finance"
    conf.mkdir(parents=True, exist_ok=True)
    for name in ("ekuaibao.local.json", "kingdee.local.json"):
        shutil.copyfile(Path("/config") / name, conf / name)
    args = argparse.Namespace(
        action="generate", workspace=root, out=root / "out", snapshot=None,
        company=data["company"], start=data["start"], end=data["end"], kind=data["kind"],
        save_snapshot=True, booking_date=None, book=[], template=None, append_book=None,
        pending_book=sorted((root / "pending").glob("*.xlsx")),
        bank_book=sorted((root / "bank").glob("*.xlsx")),
    )
    # Preview uses the same frozen outstanding ledger as generation. Hub discards its copy.
    return vouchers.run(args)


def verify(data, root):
    (folder,) = [p for p in (root / "out").iterdir() if p.is_dir()]
    report = read(folder / "审核明细.json")
    snap = read(folder / "原单快照.json")
    if any(report[k] != data[k] or snap[k] != data[k] for k in ("company", "kind", "start", "end")):
        raise ValueError("核对范围不一致")
    if report["source_complete"] is not True or snap["complete"] is not True:
        raise ValueError("取数不全")
    issued = report["issued"]
    if len(report["documents"]) != len(snap["documents"]):
        raise ValueError("缺少原单去向")
    if Counter(d["code"] for d in report["documents"]) != Counter(d["form"]["code"] for d in snap["documents"]):
        raise ValueError("原单不一致")
    if not issued:
        if list(folder.glob("*.xlsx")):
            raise ValueError("附件缺少签发记录")
        return 0
    rows, errors = read_book(folder / "凭证引入.xlsx")
    if errors or len(rows) != sum(v["lines"] for v in issued):
        raise ValueError("引入文件回读异常")
    checks = validate_personal(snap, issued, rows)
    if checks != report["business_validation"] or (data["kind"] == "personal" and len(checks) != len(issued)):
        raise ValueError("费用归并结果不一致")
    return 0


if __name__ == "__main__":
    root = Path("/job")
    req = read(root / "request.json")
    if sys.argv[1:] == ["verify"]:
        raise SystemExit(verify(req, root))
    if sys.argv[1:] != ["generate"]:
        raise ValueError("无效操作")
    raise SystemExit(execute(req, root))
