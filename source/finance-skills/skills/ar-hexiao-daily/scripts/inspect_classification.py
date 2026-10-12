#!/usr/bin/env python3
"""Read the classification list schema without modifying financial artifacts."""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="只读查询当前判定文件；不是实时智云核验"
    )
    parser.add_argument(
        "--result", required=True, help="明确日期对应的判定结果 JSON"
    )
    parser.add_argument("--ar", default="", help="按完整 AR 单号筛选")
    args = parser.parse_args(argv)
    path = Path(args.result)
    if path.suffix.lower() != ".json":
        parser.error("--result 需要判定结果 JSON 文件")
    try:
        result = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        parser.error("无法读取判定结果 JSON；请核对文件路径和内容")
    if not isinstance(result, dict):
        parser.error("判定结果必须是 JSON 对象")
    groups = {}
    for name in ("ar_summary", "auto", "hold", "exception"):
        items = result.get(name, [])
        if not isinstance(items, list) or any(
            not isinstance(item, dict) for item in items
        ):
            parser.error(f"{name} 必须是对象列表；不得当作按 AR 索引的字典")
        groups[name] = [
            item
            for item in items
            if not args.ar
            or str(item.get("ar", "")).upper() == args.ar.strip().upper()
        ]
    report = {
        "source": str(path.resolve()),
        "counts": {name: len(items) for name, items in groups.items()},
    }
    if args.ar:
        report["records"] = groups
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
