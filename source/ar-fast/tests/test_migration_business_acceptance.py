"""Business outcomes behind obsolete upstream test metadata/path assertions."""
import copy
import json
import os
from pathlib import Path
import runpy
import sys
import tempfile
import unittest

import openpyxl

CORE = Path(os.environ.get("BESTFINANCE_TEST_CORE", Path(__file__).resolve().parents[1] / "vendor/financial-core"))
sys.path.insert(0, str(CORE / "skills/ar-hexiao-daily-lab/vendor/scripts"))
import classify_hexiao as classifier
import validate_plan as validator
import apply_to_copy as writer
import baseline_receipts as baseline
import test_receipt_history as fixtures
import test_full_receipt_cumulative as full_fixtures


class MigrationBusinessAcceptance(unittest.TestCase):
    def save_ledger(self, ledger, path):
        book = openpyxl.Workbook()
        sheet = book.active
        sheet.title = "明细"
        sheet.append(["新智云单号", "实收金额", "应收金额", "计提", "回款明细", "是否结账", "收款时间", "收款方式(支/汇/现)", "差异"])
        for row in ledger.row_snapshot.values():
            sheet.append([row.get(key) for key in ("so", "sod", "yingshou", "jiti", "huikuan", "jiezhang", "shoukuan_time", "shoukuan_way", "chayi")])
        book.save(path)
        book.close()

    def chain(self):
        record, ledger = fixtures.HistoryTest().make(amount=10, prior=20, arrival="2026-08-04", paid_date="2026-07-10")
        record["cumulative_received_local"] = 30
        second = copy.deepcopy(record)
        second.update(ar="AR_SECOND", amount_local=15, amount_orig=15, cumulative_received_local=45,
                      writeoff_sequence_key=["2026-08-05", "HX_Z", "DETAIL_Z"])
        return [record, second], ledger

    def test_present_receipt_is_preserved_and_missing_receipt_is_written(self):
        for missing in (False, True):
            with self.subTest(missing=missing), tempfile.TemporaryDirectory() as temporary:
                arguments = {"amount": 10, "prior": 20, "arrival": "2026-08-04", "paid_date": "2026-08-28"} if missing else {}
                record, ledger = fixtures.HistoryTest().make(**arguments)
                path = Path(temporary) / "source.xlsx"
                self.save_ledger(ledger, path)
                original = path.read_bytes()
                plan = classifier.classify_records([record], ledger, {})
                checked = validator.validate(plan, writer.read_ledger_rows(path))
                self.assertEqual(checked["counts"], {"write": 1 if missing else 0, "skip": 0 if missing else 1, "conflict": 0})
                if missing:
                    out = path.with_name("result.xlsx")
                    writer.write_plan(path, out, checked["write"])
                    self.assertEqual(writer.verify_written(out, checked["write"]), [])
                    rows = writer.read_ledger_rows(out)
                    self.assertEqual(sum(row["回款明细"] or 0 for row in rows.values()), 30)
                    self.assertEqual(str(next(row for row in rows.values() if row["回款明细"] == 20)["收款时间"])[:10], "2026-08-28")
                    self.assertEqual(validator.validate(plan, rows)["counts"]["write"], 0)
                else:
                    row = writer.read_ledger_rows(path)[3]
                    self.assertEqual(row["收款时间"], "2026-07-10")
                    self.assertEqual(row["收款方式"], "汇")
                self.assertEqual(path.read_bytes(), original)

    def test_two_missing_receipts_leave_55_and_do_not_duplicate_prior_20(self):
        records, ledger = self.chain()
        with tempfile.TemporaryDirectory() as temporary:
            source, out = Path(temporary) / "source.xlsx", Path(temporary) / "result.xlsx"
            self.save_ledger(ledger, source)
            original = source.read_bytes()
            plan = classifier.classify_records(records, ledger, {})
            checked = validator.validate(plan, writer.read_ledger_rows(source))
            self.assertEqual(checked["counts"]["conflict"], 0)
            self.assertTrue(checked["write"])
            writer.write_plan(source, out, checked["write"])
            self.assertEqual(writer.verify_written(out, checked["write"]), [])
            rows = writer.read_ledger_rows(out)
            self.assertEqual(sum(row["应收金额"] or 0 for row in rows.values()), 100)
            self.assertEqual(sum(row["回款明细"] or 0 for row in rows.values()), 45)
            self.assertEqual([row["应收金额"] for row in rows.values() if row["是否结账"] == "否"], [55])
            self.assertEqual(validator.validate(plan, rows)["counts"]["write"], 0)
            self.assertEqual(source.read_bytes(), original)

    def test_changed_chain_amount_prevents_partial_chain_write(self):
        records, ledger = self.chain()
        plan = classifier.classify_records(records, ledger, {})
        rows = {int(key): value for key, value in baseline.ledger_rows(ledger, "SO_TEST", "SOD_TEST").items()}
        self.assertTrue(validator.validate(plan, rows)["write"])
        changes = (("current_received", 11), ("ar", "OTHER"), ("remaining_after", 69),
                   ("writeoff_sequence_key", ["2099-01-01", "X"]))
        for field, value in changes:
            with self.subTest(field=field):
                damaged = copy.deepcopy(plan)
                for item in damaged["auto"]:
                    item["row_operation"]["steps"][0][field] = value
                checked = validator.validate(damaged, rows)
                self.assertEqual(checked["write"], [])
                self.assertTrue(checked["conflict"])
        for field, value in (("收款时间", "2099-01-01"), ("回款明细", 14), ("实收SOD", "OTHER")):
            with self.subTest(second_member=field):
                damaged = copy.deepcopy(plan)
                for item in damaged["auto"]:
                    item["row_operation"]["steps"][1]["five_cols"][field] = value
                checked = validator.validate(damaged, rows)
                self.assertEqual(checked["write"], [])
                self.assertTrue(checked["conflict"])

    def test_invalid_dates_are_corrected_without_adding_money(self):
        raw = {index: {"so": "SO_SYNTHETIC", "sod": sod, "yingshou": amount, "jiti": amount,
            "huikuan": amount, "jiezhang": "是", "shoukuan_time": "20626-8-25", "shoukuan_way": "汇"}
            for index, sod, amount in ((2, "SOD_A", 40), (3, "SOD_B", 60))}
        ledger = classifier.LedgerIndex(synthetic={"so": {"SO_SYNTHETIC": [2, 3]},
            "sod": {"SOD_A": [2], "SOD_B": [3]}, "rows": raw})
        with tempfile.TemporaryDirectory() as temporary:
            source, out = Path(temporary) / "source.xlsx", Path(temporary) / "result.xlsx"
            self.save_ledger(ledger, source)
            plan = classifier.classify_records(classifier.expand_payments([full_fixtures.FullReceiptCumulativeTest().payment()], {}), ledger, {})
            checked = validator.validate(plan, writer.read_ledger_rows(source))
            self.assertEqual(checked["counts"], {"write": 2, "skip": 0, "conflict": 0})
            writer.write_plan(source, out, checked["write"])
            self.assertEqual(writer.verify_written(out, checked["write"]), [])
            rows = writer.read_ledger_rows(out)
            self.assertEqual(sum(row["回款明细"] for row in rows.values()), 100)
            self.assertTrue(all(str(row["收款时间"])[:10] == "2026-08-25" for row in rows.values()))
            self.assertEqual(validator.validate(plan, rows)["counts"]["write"], 0)

    def test_rebinding_module_is_available_without_old_container_path(self):
        functions = runpy.run_path(str(CORE / "backend/app/ar_material_rebinding.py"))
        key = baseline.group_key("SO_TEST", "SOD_TEST")
        event = json.dumps(["AR_TEST", "SO_TEST", "SOD_TEST", "HX_TEST"])
        group = {"baseline_receivable": 1000, "scope_only": True, "events": {},
                 "ordinary_events": {event: {"signature": [400, "2026-09-03", "汇"]}}}
        ledger = {"baseline_receipts": {key: group}}
        rows = [{"so": "SO_TEST", "sod": "SOD_TEST", "amount": 0, "date": "", "method": ""}]
        changed, audit = functions["rebind_missing_baseline_events"](ledger, functions["differences_from_current_rows"](ledger, rows))
        self.assertTrue(audit)
        self.assertEqual(changed["baseline_receipts"][key]["ordinary_events"], {})
        self.assertIn(event, changed["baseline_receipts"][key]["unbound_ordinary_events"])
        baseline.validate_journal(changed["baseline_receipts"])
        self.assertIn(event, ledger["baseline_receipts"][key]["ordinary_events"])


if __name__ == "__main__":
    unittest.main()
