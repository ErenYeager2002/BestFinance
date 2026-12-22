from pathlib import Path
import os
import zipfile
from xml.etree import ElementTree


def validate_artifact(file_path: Path, name: str) -> None:
    if os.path.getsize(file_path) == 0:
        raise ValueError("文件为空，尚不能交付")
    suffix = Path(name).suffix.lower()
    members = {
        ".xlsx": ("[Content_Types].xml", "xl/workbook.xml"),
        ".xlsm": ("[Content_Types].xml", "xl/workbook.xml"),
        ".docx": ("[Content_Types].xml", "word/document.xml"),
        ".pptx": ("[Content_Types].xml", "ppt/presentation.xml"),
    }
    namespaces = {
        "[Content_Types].xml": ("Types", "package/2006/content-types", "package/content-types"),
        "xl/workbook.xml": ("workbook", "spreadsheetml/2006/main", "spreadsheetml/main"),
        "word/document.xml": ("document", "wordprocessingml/2006/main", "wordprocessingml/main"),
        "ppt/presentation.xml": ("presentation", "presentationml/2006/main", "presentationml/main"),
    }
    if suffix in members or suffix == ".zip":
        with zipfile.ZipFile(file_path) as archive:
            if not archive.namelist():
                raise ValueError("压缩包没有内容")
            entries = archive.infolist()
            if len(entries) > 20000 or sum(item.file_size for item in entries) > 512 * 1024 * 1024:
                raise ValueError("压缩内容超过交付检查上限，请拆分文件")
            # Stream every member to verify CRC without retaining payloads.
            total = 0
            for item in entries:
                with archive.open(item) as stream:
                    while chunk := stream.read(1024 * 1024):
                        total += len(chunk)
                        if total > 512 * 1024 * 1024:
                            raise ValueError("压缩内容超过交付检查上限，请拆分文件")
            for member in members.get(suffix, ()):
                if archive.getinfo(member).file_size > 16 * 1024 * 1024:
                    raise ValueError("Office 结构文件超过交付检查上限")
                with archive.open(member) as stream:
                    xml = stream.read(16 * 1024 * 1024 + 1)
                if len(xml) > 16 * 1024 * 1024:
                    raise ValueError("Office 结构文件超过交付检查上限")
                root = ElementTree.fromstring(xml)
                tag, transitional, strict = namespaces[member]
                if root.tag not in (
                    f"{{http://schemas.openxmlformats.org/{transitional}}}{tag}",
                    f"{{http://purl.oclc.org/ooxml/{strict}}}{tag}",
                ):
                    raise ValueError(f"Office 结构文件不匹配：{member}")
    else:
        with open(file_path, "rb") as stream:
            header = stream.read(8)
        if suffix == ".pdf" and not header.startswith(b"%PDF-"):
            raise ValueError("文件内容不是 PDF")
