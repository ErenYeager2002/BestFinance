import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SKILL = Path(__file__).resolve().parents[1]


class RescanCliBase(unittest.TestCase):
    def run_rescan(self, workspace, *args):
        return subprocess.run(
            [
                sys.executable,
                str(SKILL / "scripts/rescan_holds.py"),
                "--workspace",
                str(workspace),
                *args,
            ],
            cwd=SKILL,
            capture_output=True,
            text=True,
            timeout=15,
        )


class RescanCliTest(RescanCliBase):
    def test_json_cannot_be_passed_as_profit_workbook_even_when_no_holds(self):
        with tempfile.TemporaryDirectory() as directory:
            ws = Path(directory) / "work"
            wrong = Path(directory) / "batch-ledger.json"
            wrong.write_text("{}")
            result = self.run_rescan(ws, "--ledger", str(wrong))
            self.assertEqual(
                result.returncode, 2, result.stdout + result.stderr
            )
            self.assertIn("--ledger", result.stderr)
            self.assertFalse((ws / "03_台账/挂账台账.xlsx").exists())
            self.assertEqual(wrong.read_text(), "{}")


class InvalidClassificationTest(RescanCliBase):
    def test_malformed_result_fails_clearly_without_modifying_hold_ledger(
        self,
    ):
        with tempfile.TemporaryDirectory() as directory:
            ws = Path(directory) / "work"
            input_file = Path(directory) / "result.json"
            input_file.write_text(
                json.dumps({"auto": {"unexpected": "mapping"}})
            )
            result = self.run_rescan(
                ws, "--result", str(input_file), "--no-reclassify"
            )
            self.assertEqual(result.returncode, 2)
            self.assertIn("auto 必须是对象列表", result.stderr)
            self.assertNotIn("Traceback", result.stderr)
            self.assertFalse((ws / "03_台账/挂账台账.xlsx").exists())


class WorkbookFailureTest(RescanCliBase):
    def test_unreadable_workbook_does_not_save_a_merge_as_success(self):
        with tempfile.TemporaryDirectory() as directory:
            ws = Path(directory) / "work"
            input_file = Path(directory) / "result.json"
            input_file.write_text(
                json.dumps({"auto": [], "hold": [], "exception": []})
            )
            ledger = Path(directory) / "profit.xlsx"
            ledger.write_bytes(b"not a workbook")
            result = self.run_rescan(
                ws, "--result", str(input_file), "--ledger", str(ledger)
            )
            self.assertEqual(
                result.returncode, 2, result.stdout + result.stderr
            )
            self.assertIn("未保存挂账台账", result.stderr)
            self.assertNotIn("重扫完成", result.stdout)
            self.assertFalse((ws / "03_台账/挂账台账.xlsx").exists())

    def test_explicit_merge_only_remains_supported_and_repeatable(self):
        with tempfile.TemporaryDirectory() as directory:
            ws = Path(directory) / "work"
            input_file = Path(directory) / "result.json"
            input_file.write_text(
                json.dumps({"auto": [], "hold": [], "exception": []})
            )
            for _ in range(2):
                result = self.run_rescan(
                    ws, "--result", str(input_file), "--no-reclassify"
                )
                self.assertEqual(
                    result.returncode, 0, result.stdout + result.stderr
                )
            from openpyxl import load_workbook

            workbook = load_workbook(
                ws / "03_台账/挂账台账.xlsx", read_only=True
            )
            self.assertEqual(workbook.active.max_row, 1)
            workbook.close()


class EnvironmentCheckTest(unittest.TestCase):
    def test_missing_dependencies_are_reported_before_execution_without_secrets(
        self,
    ):
        with tempfile.TemporaryDirectory() as directory:
            env = {
                **os.environ,
                "PYTHONPATH": "",
                "ZHIYUN_PASS": "fake-private-value-347",
            }
            p = subprocess.run(
                [
                    sys.executable,
                    "-S",
                    str(SKILL / "scripts/check_environment.py"),
                ],
                cwd=directory,
                env=env,
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertIn('"missing_dependencies"', p.stdout)
            report = json.loads(p.stdout)
            self.assertEqual(p.returncode, 2)
            self.assertIn("openpyxl", report["missing_dependencies"])
            self.assertNotIn("fake-private-value-347", p.stdout + p.stderr)
            self.assertEqual(list(Path(directory).iterdir()), [])


class FetchDependencyTest(unittest.TestCase):
    def test_fetch_fails_before_login_when_excel_dependency_is_missing(self):
        with tempfile.TemporaryDirectory() as directory:
            env = {
                **os.environ,
                "PYTHONPATH": "",
                "MD_PSS_ID": "",
                "ZHIYUN_USER": "",
                "ZHIYUN_PASS": "",
            }
            p = subprocess.run(
                [
                    sys.executable,
                    "-S",
                    str(SKILL / "scripts/fetch_zhiyun.py"),
                    "--date",
                    "2026-10-01",
                    "--workspace",
                    str(Path(directory) / "work"),
                ],
                cwd=directory,
                env=env,
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(p.returncode, 2)
            self.assertIn("缺少 Python 依赖", p.stderr)
            self.assertIn("openpyxl", p.stderr)
            self.assertNotIn("正在登录", p.stdout)
            self.assertEqual(list(Path(directory).iterdir()), [])


class ClassificationQueryTest(unittest.TestCase):
    def test_ar_query_reads_list_contract_without_changing_result(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "result.json"
            payload = {
                "ar_summary": [
                    {"ar": "ARTEST001", "so_count": 2},
                    {"ar": "ARTEST002"},
                ],
                "auto": [{"ar": "ARTEST001", "so": "SOTEST001"}],
                "hold": [{"ar": "ARTEST001", "so": "SOTEST002", "code": "E3"}],
                "exception": [],
            }
            path.write_text(json.dumps(payload))
            before = hashlib.sha256(path.read_bytes()).digest()
            p = subprocess.run(
                [
                    sys.executable,
                    str(SKILL / "scripts/inspect_classification.py"),
                    "--result",
                    str(path),
                    "--ar",
                    "ARTEST001",
                ],
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(p.returncode, 0, p.stderr)
            report = json.loads(p.stdout)
            self.assertEqual(
                report["counts"],
                {"ar_summary": 1, "auto": 1, "hold": 1, "exception": 0},
            )
            self.assertEqual(report["records"]["ar_summary"][0]["so_count"], 2)
            self.assertEqual(
                hashlib.sha256(path.read_bytes()).digest(), before
            )


class InvalidJsonFileTest(RescanCliBase):
    def test_invalid_json_reports_input_error_without_writing_hold_ledger(
        self,
    ):
        with tempfile.TemporaryDirectory() as directory:
            ws = Path(directory) / "work"
            input_file = Path(directory) / "broken.json"
            input_file.write_text("{broken")
            result = self.run_rescan(
                ws, "--result", str(input_file), "--no-reclassify"
            )
            self.assertEqual(result.returncode, 2)
            self.assertIn("判定结果读取失败", result.stderr)
            self.assertNotIn("Traceback", result.stderr)
            self.assertFalse((ws / "03_台账/挂账台账.xlsx").exists())
