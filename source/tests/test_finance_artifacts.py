"""Ordinary chat file delivery must not bypass controlled voucher generation."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from fastapi import HTTPException

from qwenpaw.hub import finance_artifacts as guard


HEADER = (
    "凭证号 # number", "摘要 # explanation", "*科目.编码 # account.number",
    "科目.名称 # account.name", "借方 # debitamount", "贷方 # creditamount",
)
ENTRY = ("93", "付：某人报销招待费", "540117", "主营业务成本_业务招待费", "50.50", "")
XMLNS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"


class FinanceArtifactTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.file = Path(temporary.name) / "payload"

    def workbook(self, *rows, shared=False):
        strings = []
        xml = [f'<worksheet xmlns="{XMLNS}"><sheetData>']
        for i, row in enumerate(rows, 1):
            xml.append(f'<row r="{i}">')
            for j, value in enumerate(row):
                if not value:
                    continue
                ref = f'{chr(65+j)}{i}'
                if shared:
                    xml.append(f'<c r="{ref}" t="s"><v>{len(strings)}</v></c>')
                    strings.append(f'<si><r><t>{value[:3]}</t></r><r><t>{value[3:]}</t></r></si>')
                else:
                    xml.append(f'<c r="{ref}" t="inlineStr"><is><t>{value}</t></is></c>')
            xml.append("</row>")
        xml.append("</sheetData></worksheet>")
        with ZipFile(self.file, "w") as archive:
            archive.writestr("xl/worksheets/sheet1.xml", "<worksheet/>")
            archive.writestr("xl/worksheets/sheet2.xml", "".join(xml))
            if shared:
                archive.writestr("xl/sharedStrings.xml", f'<sst xmlns="{XMLNS}">{"".join(strings)}</sst>')

    def blocked(self, name="结果.xlsx"):
        original = self.file.read_bytes()
        with self.assertRaises(HTTPException) as caught:
            guard.assert_not_manual_voucher(self.file, name)
        self.assertEqual(caught.exception.status_code, 409)
        self.assertIn("run_finance_voucher", caught.exception.detail)
        self.assertEqual(self.file.read_bytes(), original)

    def test_tagged_template_after_renaming_and_nonpersonal_rows(self):
        for shared in (True, False):
            with self.subTest(shared=shared):
                ordinary = ("92", "银行转账", "100201", "银行存款", "", "23")
                self.workbook(("记账凭证 # gl_voucher",), (), HEADER, *([ordinary] * 50),
                              ENTRY, shared=shared)
                self.blocked()

    def test_travel_code_or_name_and_personal_filename(self):
        for code, account in (("540116", ""), ("550111", ""), ("550209", ""),
                              ("5401", "主营业务成本_差旅费")):
            self.workbook(HEADER, ("7", "付款", code, account, "120", ""))
            self.blocked("凭证引入.XLSX")
        self.workbook(HEADER, ("7", "付款", "540117", "", "120", ""), shared=True)
        self.blocked("个人报销_引入.xlsm")

    def test_plain_headers_need_import_evidence(self):
        labels = ("凭证号", "摘要", "科目编码", "科目名称", "借方金额", "贷方金额")
        self.workbook(labels, ENTRY, shared=True)
        guard.assert_not_manual_voucher(self.file, "费用核对.xlsx")
        self.blocked("金蝶凭证导入.xlsx")

    def test_unrelated_files_empty_template_and_other_vouchers_pass(self):
        self.workbook(("姓名", "摘要", "科目", "金额"), ENTRY)
        guard.assert_not_manual_voucher(self.file, "个人报销差旅_金蝶凭证对照.xlsx")
        self.workbook(HEADER)
        guard.assert_not_manual_voucher(self.file, "个人报销凭证引入.xlsx")
        self.workbook(HEADER, ("2", "供应商服务费", "2202", "应付账款", "300", ""))
        guard.assert_not_manual_voucher(self.file, "凭证引入.xlsx")
        self.file.write_bytes(b"unrelated")
        guard.assert_not_manual_voucher(self.file, "差旅报销.pdf")
        guard.assert_not_manual_voucher(self.file, "历史报表.xls")

    def test_reject_dtd_and_oversized_archive(self):
        for encoding in ("utf-8", "utf-16"):
            with ZipFile(self.file, "w") as archive:
                archive.writestr("xl/worksheets/sheet1.xml",
                                 '<!DOCTYPE worksheet><worksheet/>'.encode(encoding))
            with self.assertRaisesRegex(ValueError, "DTD"):
                guard.assert_not_manual_voucher(self.file, "导入.xlsx")
        self.workbook(HEADER, ENTRY)
        with patch.object(guard, "_LIMIT", 16), self.assertRaises(ValueError):
            guard.assert_not_manual_voucher(self.file, "导入.xlsx")
