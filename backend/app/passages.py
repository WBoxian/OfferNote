"""Bounded child windows for search; return their source paragraphs for reading."""

from dataclasses import dataclass
import re

TITLE = re.compile(
    r"^(?:#{1,6}\s+|第[一二三四五六七八九十\d]+[章节]\s*|\d+(?:\.\d+)+\s+)(.+)"
)
CAPTION = re.compile(r"^(?:图(?:注|片|\s*\d+)|Figure\s+\d+|!\[)", re.I)
DIVIDER = re.compile(r"^[| :\t-]+$")


@dataclass(frozen=True)
class Layout:
    size: int = 192
    overlap: int = 0
    parent: int = 448

    def __post_init__(self):
        if not (
            0 <= self.overlap < self.size <= 224 and self.size <= self.parent <= 960
        ):
            raise ValueError("Invalid passage limits")


@dataclass(frozen=True)
class Passage:
    chapter: str
    kind: str
    first: int
    last: int
    text: str


def windows(text, size, overlap):
    for start in range(0, len(text), size - overlap):
        yield text[start : start + size]
        if start + size >= len(text):
            break


def table_line(value):
    return value.count("|") >= 2 or re.search(r"\S\s{3,}\S", value)


def pdf_paragraphs(page):
    """Join soft CJK wraps only within the same unindented body paragraph on a PDF page."""
    output, pending = [], False
    for line in page.split("\n"):
        body = bool(line) and not (
            line[0].isspace()
            or TITLE.match(line)
            or CAPTION.match(line)
            or table_line(line)
        )
        if pending and body and re.match(r"[\u3400-\u9fff]", line):
            output[-1] += line
        else:
            output.append(line)
        pending = body and len(line) >= 24 and re.search(r"[\u3400-\u9fff]$", line)
    return "\n".join(output)


def elements(text):
    """Preserve literal page boundaries. Never dereference Markdown links."""
    for page, raw in enumerate(text.split("\f"), 1):
        for line in raw.splitlines():
            value = line.strip()
            if not value or DIVIDER.fullmatch(value):
                continue
            if (heading := TITLE.match(value)) and len(value) <= 96:
                yield page, "heading", heading[1].strip()
            elif CAPTION.match(value):
                yield (
                    page,
                    "caption",
                    re.sub(r"!\[([^\]]*)\]\([^)]+\)", r"图注 \1", value),
                )
            elif table_line(value):
                yield (
                    page,
                    "table",
                    " | ".join(
                        cell.strip()
                        for cell in re.split(r"\||\s{3,}", value.strip("|"))
                    ),
                )
            else:
                yield page, "body", value


def passages(text, limit=448):
    """Pack paragraphs within a heading. Repeat table headers on split and join only explicit continuations."""
    title, kind, header = "", "", ""
    start = end = 1
    body = ""

    for page, tag, line in elements(text):
        if tag == "heading":
            if body:
                yield Passage(title, kind, start, end, body)
            title, body, kind, header = line, "", "", ""
            continue
        if tag == "body" and kind == "caption":
            tag = "caption"
            continuation = True
        else:
            continuation = False
        if tag == "table" and kind == "table" and line == header and page == end + 1:
            # A repeated header is not another row and must not consume retrieval slots.
            end = page
            continue
        if body and (
            tag != kind
            or (tag == "caption" and not continuation)
            or (tag == "table" and page != end)
        ):
            yield Passage(title, kind, start, end, body)
            body, header = "", ""
        kind = tag
        if not body and tag == "table" and len(line) < limit // 2:
            header = line
        # Ordinary rows never straddle chunks. Exceptionally wide rows keep their header.
        prefix = header + "\n" if header and line != header else ""
        for part in windows(line, limit - len(prefix), 0):
            if body and len(body) + 1 + len(part) > limit:
                yield Passage(title, kind, start, end, body)
                body = ""
            if not body:
                body, start = prefix + part, page
            else:
                body += "\n" + part
            end = page
    if body:
        yield Passage(title, kind, start, end, body)


def split_document(text, layout=Layout(), *, structured=True):
    if structured:
        return list(passages(text, layout.parent))
    # Fixed-window comparator: same extracted characters, no heading or table hints.
    return [
        Passage("", "flat", 1, 1, part)
        for part in windows(text, layout.size, layout.overlap)
        if part.strip()
    ]


def child_texts(passage, layout):
    """The optional section prefix counts toward the BGE encoder's 256-token ceiling."""
    return [
        ((passage.chapter[:24] + " ") if passage.chapter else "") + chunk
        for chunk in windows(passage.text, layout.size, layout.overlap)
    ]
