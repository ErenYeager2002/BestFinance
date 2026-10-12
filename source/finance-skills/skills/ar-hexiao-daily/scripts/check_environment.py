#!/usr/bin/env python3
"""Read-only dependency and optional browser checks before ERP access."""

from __future__ import annotations

import argparse
import importlib
import json
import os
from pathlib import Path
import shlex
import sys

DEPENDENCIES = ("openpyxl", "xlrd", "requests", "playwright", "keyring")


def missing_dependencies() -> list[str]:
    missing = []
    for name in DEPENDENCIES:
        try:
            importlib.import_module(name)
        except (ImportError, OSError):
            missing.append(name)
    return missing


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="只读检查依赖，不取数、不写业务文件"
    )
    parser.add_argument(
        "--browser",
        action="store_true",
        help="实际启动并关闭一次浏览器，不联网",
    )
    args = parser.parse_args(argv)
    missing = missing_dependencies()
    report = {
        "python": sys.executable,
        "dependency_directory": os.environ.get("PIP_TARGET", ""),
        "missing_dependencies": missing,
        "install_command": (
            (
                shlex.quote(sys.executable)
                + " -m pip install "
                + " ".join(missing)
            )
            if missing
            else ""
        ),
        "browser_directory": os.environ.get("PLAYWRIGHT_BROWSERS_PATH", ""),
        "environment_credentials_available": bool(
            os.environ.get("MD_PSS_ID")
            or (
                os.environ.get("ZHIYUN_USER") and os.environ.get("ZHIYUN_PASS")
            )
        ),
    }
    failed = bool(missing)
    if args.browser and not missing:
        try:
            from playwright.sync_api import sync_playwright

            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(headless=True)
                browser.close()
            report["browser_launch"] = "passed"
        except Exception as error:
            report["browser_launch"] = "failed"
            report["browser_error_type"] = type(error).__name__
            failed = True
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 2 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
