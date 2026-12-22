"""Detect personal reimbursement imports at ordinary chat file publication."""
from pathlib import Path
import re
import zipfile
from xml.etree import ElementTree as ET

from fastapi import HTTPException


# The import template identifies columns by tags, not by their positions.
_TAGS = {
    "number", "explanation", "account.number", "account.name",
    "debitamount", "creditamount",
}
_LABELS = {
    "凭证号": "number", "凭证字号": "number", "摘要": "explanation",
    "科目编码": "account.number", "科目代码": "account.number",
    "科目名称": "account.name", "科目": "account.name",
    "借方": "debitamount", "借方金额": "debitamount",
    "贷方": "creditamount", "贷方金额": "creditamount",
}
_TRAVEL_CODES = {"540116", "550111", "550209"}
_PERSONAL = re.compile(r"(?<!对公)报销|差旅|出差")
_IMPORT = re.compile(r"凭证.*(?:引入|导入)|金蝶.*凭证")
_SHEET = re.compile(r"xl/worksheets/[^/]+\.xml", re.I)
_LIMIT = 512 * 1024 * 1024  # Same expanded-size limit as validate_artifact.


class _Rows(ET.TreeBuilder):
    """Stream one row or shared string at a time. Excel XML requires no DTD."""

    def __init__(self, element, consume):
        super().__init__()
        self.element = element
        self.consume = consume
        self.container = None

    def doctype(self, name, pubid, system):
        raise ValueError("不允许在工作簿中使用 DTD")

    def start(self, tag, attrs):
        node = super().start(tag, attrs)
        if tag.rsplit("}", 1)[-1] in ("sheetData", "sst"):
            self.container = node
        return node

    def end(self, tag):
        node = super().end(tag)
        if tag.rsplit("}", 1)[-1] == self.element:
            self.consume(node)
            if self.container is not None:
                self.container.clear()
        return node


def _scan(archive, info, element, consume):
    parser = ET.XMLParser(target=_Rows(element, consume))
    with archive.open(info) as source:
        while chunk := source.read(64 * 1024):
            parser.feed(chunk)
    parser.close()


def _text(node):
    return "".join(part.text or "" for part in node.findall(".//{*}t")).strip()


def _cells(row, shared):
    values = {}
    for index, cell in enumerate(row.findall("{*}c")):
        column = cell.get("r", "").rstrip("0123456789") or str(index)
        value = cell.findtext("{*}v") or ""
        if cell.get("t") == "s":
            # Non-matching strings still establish that an account is populated.
            value = shared.get(value, "…" if value else "")
        elif cell.get("t") == "inlineStr":
            value = _text(cell)
        if value.strip():
            values[column] = value.strip()
    return values


def _header(values, allow_labels):
    fields = {}
    for column, value in values.items():
        label, _, tag = value.partition("#")
        tag = tag.strip().lower()
        if tag in _TAGS:
            fields[tag] = column
        elif allow_labels:
            key = _LABELS.get(re.sub(r"[*：:.\s]", "", label))
            if key:
                fields[key] = column
    if ({"number", "explanation", "debitamount", "creditamount"} <= fields.keys()
            and ("account.name" in fields or "account.number" in fields)):
        return fields
    return {}


class _NotImportSheet(Exception):
    pass


def _inspect_sheet(archive, info, shared, name):
    allow_labels = bool(_IMPORT.search(name))
    named_personal = bool(_PERSONAL.search(name))
    columns = {}
    scanned = 0

    def inspect(row):
        nonlocal allow_labels, columns, scanned
        values = _cells(row, shared)
        if not columns:
            scanned += 1
            if scanned > 16:  # The actual template uses rows 1 and 3.
                raise _NotImportSheet
            allow_labels |= any("gl_voucher" in value.lower() for value in values.values())
            columns = _header(values, allow_labels)
            return
        summary = values.get(columns["explanation"], "")
        code = values.get(columns.get("account.number"), "")
        account = values.get(columns.get("account.name"), "")
        if not (code or account) or not (
            values.get(columns["debitamount"]) or values.get(columns["creditamount"])
        ):
            return
        if (named_personal or _PERSONAL.search(summary) or "差旅" in account
                or code in _TRAVEL_CODES):
            raise HTTPException(
                409, "检测到个人报销或差旅的金蝶凭证引入表。请调用 run_finance_voucher "
                "生成并交付已校验的模板，勿手工制表或重复发送。",
            )

    try:
        _scan(archive, info, "row", inspect)
    except _NotImportSheet:
        pass


def assert_not_manual_voucher(staged: Path, name: str) -> None:
    """Inspect OOXML only, without extracting members or following external links."""
    suffix = Path(name).suffix.lower()
    if suffix not in {".xlsx", ".xlsm", ".xltx", ".xltm", ".xls"}:
        return
    if suffix == ".xls" and not zipfile.is_zipfile(staged):
        return  # Legacy BIFF is not the OOXML import template.
    with zipfile.ZipFile(staged) as archive:
        entries = archive.infolist()
        if len(entries) > 20000 or sum(i.file_size for i in entries) > _LIMIT:
            raise ValueError("工作簿超过交付检查上限")
        shared = {}
        index = 0

        def remember(node):
            nonlocal index
            value = _text(node)
            # Retain only relevant text, never the workbook's full shared-string table.
            if ("#" in value or _PERSONAL.search(value) or value in _TRAVEL_CODES
                    or re.sub(r"[*：:.\s]", "", value) in _LABELS):
                shared[str(index)] = value
            index += 1

        for info in entries:
            if info.filename.lower() == "xl/sharedstrings.xml":
                _scan(archive, info, "si", remember)
        for info in entries:
            if _SHEET.fullmatch(info.filename):
                _inspect_sheet(archive, info, shared, name)
