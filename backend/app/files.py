import io
import zipfile
from pathlib import Path
from xml.etree import ElementTree

from pypdf import PdfReader

from .passages import pdf_paragraphs

MAX_BYTES = 5 * 1024 * 1024
MAX_CHARS = 24000


def word_layout(root, ns):
    """Keep explicit page breaks, titles, image descriptions and cell boundaries."""

    def tag(name):
        return "{%s}%s" % (ns["w"], name)

    def paragraph(node):
        parts = []
        for el in node.iter():
            if el.tag == tag("t"):
                parts.append(el.text or "")
            elif el.tag == tag("br"):
                parts.append("\f" if el.get(tag("type")) == "page" else "\n")
            elif el.tag.endswith("}docPr") and el.get("descr"):
                parts.append("\n图注 " + el.get("descr"))
        style = node.find("w:pPr/w:pStyle", ns)
        heading = style is not None and style.get(tag("val"), "").lower().startswith(
            ("heading", "标题")
        )
        return ("# " if heading else "") + "".join(parts)

    for block in root.find("w:body", ns):
        if block.tag == tag("p"):
            yield paragraph(block)
        elif block.tag == tag("tbl"):
            for row in block.findall("w:tr", ns):
                cells = [
                    " ".join(paragraph(p) for p in cell.findall("w:p", ns))
                    for cell in row.findall("w:tc", ns)
                ]
                yield "| " + " | ".join(cells) + " |"


def extract_text(name: str, content: bytes, *, structured=False) -> str:
    suffix = Path(name).suffix.lower()
    if not content or len(content) > MAX_BYTES:
        raise ValueError("请上传非空且不超过 5 MB 的文件。")
    try:
        if suffix in (".txt", ".md"):
            text = content.decode("utf-8-sig")
        elif suffix == ".pdf":
            reader = PdfReader(io.BytesIO(content))
            if reader.is_encrypted:
                raise ValueError("请先解除 PDF 密码保护。")
            if len(reader.pages) > 30:
                raise ValueError("PDF 最多支持 30 页。")
            if structured:
                text = "\f".join(
                    pdf_paragraphs(page.extract_text(extraction_mode="layout") or "")
                    for page in reader.pages
                )
            else:
                text = "\n".join(page.extract_text() or "" for page in reader.pages)
        elif suffix == ".docx":
            with zipfile.ZipFile(io.BytesIO(content)) as archive:
                info = archive.getinfo("word/document.xml")
                if info.file_size > 2 * 1024 * 1024:
                    raise ValueError("Word 文档正文过大，请精简后重试。")
                root = ElementTree.fromstring(archive.read(info))
                ns = {
                    "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
                }
                text = (
                    "\n".join(word_layout(root, ns))
                    if structured
                    else "\n".join(
                        "".join(node.itertext()) for node in root.findall(".//w:p", ns)
                    )
                )
        else:
            raise ValueError("支持文字版 PDF、DOCX、UTF-8 TXT 和 Markdown。")
    except ValueError:
        raise
    except Exception:
        raise ValueError("文件无法解析，请换用文字版 PDF 或直接粘贴文本。") from None
    text = text.strip(" \r\n\t") if structured else text.strip()
    if len(text.strip()) < 10:
        raise ValueError(
            "未提取到足够文字。扫描图片暂不支持 OCR，请换用文字版或粘贴文本。"
        )
    if len(text) > MAX_CHARS:
        raise ValueError("正文超过 24,000 字符，请精简后上传；不会静默截断。")
    return text
