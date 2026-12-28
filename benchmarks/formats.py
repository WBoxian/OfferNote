"""Round-trip controlled manuals through real file uploads, indexing and search.

Requires python-docx and a Chromium installation with a Chinese system font.
The ASGI service, generated DOCX/PDF files and index are disposable. No API calls.
"""

from collections import Counter
from html import escape
from io import BytesIO
from unittest.mock import patch
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient
from manuals import corpus

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))


def blocks(text):
    # Convert the fixture's Markdown into native table cells, headings and page breaks.
    for n, page in enumerate(text.split("\f")):
        if n:
            yield "break", ""
        header = False
        for line in page.splitlines():
            if not line.strip():
                continue
            if line.startswith("|"):
                cells = [s.strip() for s in line.strip("|").split("|")]
                if all(c.strip("-") == "" for c in cells):
                    continue
                yield "row" if header else "table", cells
                header = True
            elif line.startswith("#"):
                yield "heading", line.lstrip("# ")
                header = False
            else:
                yield "paragraph", line
                header = False


def docx(text):
    from docx import Document

    doc = Document()
    table = None
    for kind, value in blocks(text):
        if kind == "heading":
            doc.add_heading(value, 2)
        elif kind == "break":
            doc.add_page_break()
        elif kind == "paragraph":
            doc.add_paragraph(value)
        else:
            if kind == "table":
                table = doc.add_table(0, len(value), style="Table Grid")
            for cell, field in zip(table.add_row().cells, value, strict=True):
                cell.text = field
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


def pdf(page, text, margin):
    body = [
        """<!doctype html><html lang="zh-CN"><meta charset="utf-8"><style>
      @page{size:A4;margin:20mm}
      body{margin:0;font:14px/1.75 "Microsoft YaHei","Noto Sans CJK SC",sans-serif}
      h2{font-size:18px}table{border-collapse:collapse;table-layout:fixed;width:100%}
      td{border:1px solid #333;padding:6px}tr:first-child{font-weight:bold}
      article+article{break-before:page}
      </style><article>"""
    ]
    table, section = False, 0
    for kind, value in blocks(text):
        if table and kind != "row":
            body.append("</table>")
            table = False
        if kind == "heading":
            section += 1
            body.append(f"<h2>第{section}节 {escape(value)}</h2>")
        elif kind == "break":
            body.append("</article><article>")
        elif kind == "paragraph":
            body.append(f"<p>{escape(value)}</p>")
        else:
            if kind == "table":
                table = True
                body.append("<table>")
            body.append(
                "<tr>" + "".join(f"<td>{escape(x)}</td>" for x in value) + "</tr>"
            )
    body.append("</article></html>")
    page.set_content("".join(body).replace("margin:20mm", f"margin:20mm {margin}mm"))
    output = page.pdf(prefer_css_page_size=True)
    from pypdf import PdfReader

    if len(PdfReader(BytesIO(output)).pages) != 2:
        raise ValueError("Expected exactly two pages")
    return output


def contains(q, parents):
    return all(any(s in p["text"] for p in parents) for s in q.required)


def observe(q, name, parents, results):
    # Exact strings, with no removal of whitespace inserted by the file reader.
    rank = next(
        (
            k
            for k in range(1, len(results) + 1)
            if contains(q, [p for p in results[:k] if p["name"] == name])
        ),
        0,
    )
    indexed = contains(q, parents)
    if rank and not indexed:
        raise ValueError("A hit outside the stored passages")
    intact = None
    if q.field in {"table", "caption"}:
        intact = any(
            p["kind"] == q.field
            and contains(q, [p])
            and (p["first"], p["last"]) == ((1, 2) if q.field == "table" else (2, 2))
            and (q.field != "table" or p["text"].count("观察阶段") == 1)
            for p in parents
        )
    # Diagnostic only. Count evidence recovered by ignoring newlines at scoring time.
    loose = contains(
        q, [{"text": p["text"].replace("\n", "")} for p in results if p["name"] == name]
    )
    return [indexed, intact, rank, loose]


def describe(queries, observations):
    counts = {}
    for q, (available, intact, rank, loose) in zip(queries, observations, strict=True):
        if (
            rank not in range(4)
            or (rank and not loose)
            or (rank or intact)
            and not available
        ):
            raise ValueError("Inconsistent extraction or ranking")
        c = counts.setdefault(q.field, Counter())
        c.update(
            n=1, indexed=available, top1=rank == 1, top3=rank > 0, loose_top3=loose
        )
        if intact is not None:
            c.update(intact=intact)
    total = Counter()
    for row in counts.values():
        total.update(row)
    return {"totals": total, "by_field": counts}


def evaluate_format(client, kind, render, docs, queries):
    names = list(docs)
    records = {}
    # Product limit: 5 workspaces x 8 files, with 6 held-out files per workspace.
    for i in range(5):
        wid = client.post("/api/workspaces", json={"name": f"{kind}-{i}"}).json()["id"]
        root = f"/api/workspaces/{wid}/knowledge"
        mapping = {k: k.removesuffix(".md") + "." + kind for k in names[i::5]}
        for key, filename in mapping.items():
            r = client.post(root, files={"file": (filename, render(docs[key]))})
            r.raise_for_status()
        if len(r.json()) != 8:
            raise ValueError("Missing index after import")
        with client.app.state.store.connect() as con:
            stored = {
                name: json.loads(body)[0]
                for name, body in con.execute(
                    "SELECT name,body FROM sources WHERE wid=?", (wid,)
                )
            }
        for j, q in enumerate(queries):
            if q.doc not in mapping:
                continue
            data = client.post(root + "/search", json={"q": q.query, "mode": "hybrid"})
            data.raise_for_status()
            output = data.json()
            if output["mode"] != "hybrid" or not output["encoder"].startswith("bge"):
                raise ValueError("Full local BGE index required")
            name = mapping[q.doc]
            records[j] = observe(q, name, stored[name], output["results"])
    observations = [records[j] for j in range(len(queries))]
    return {**describe(queries, observations), "observations": observations}


def run(browser):
    from app.main import app
    from app.retrieval import bank
    import docx as word
    import pypdf

    page = browser.new_page()
    docs, _, queries = corpus()
    result = {
        "files_per_format": len(docs),
        "workspaces_per_format": 5,
        "browser": browser.version,
        "pypdf": pypdf.__version__,
        "python_docx": word.__version__,
        "encoder": bank().encoder.name,
        "columns": [
            "both_indexed",
            "intact_structure_or_null",
            "joint_rank_within_3_or_0",
            "found_if_newlines_ignored",
        ],
        "formats": {},
    }
    with TestClient(app) as client:

        def replay(name, kind, render):
            record = evaluate_format(client, kind, render, docs, queries)
            print(name, record["totals"], flush=True)
            result["formats"][name] = record

        replay("md", "md", str.encode)
        replay("docx", "docx", docx)
        for tag, margin in (("a4", 20), ("narrow", 28)):
            files = {text: pdf(page, text, margin) for text in docs.values()}
            with patch("app.files.pdf_paragraphs", lambda s: s):
                replay(tag + "_raw", "pdf", files.__getitem__)
            replay(tag + "_reflow", "pdf", files.__getitem__)
    return result


if __name__ == "__main__":
    from playwright.sync_api import sync_playwright

    with TemporaryDirectory(prefix="offernote-formats-") as td:
        os.environ.update(
            TMP=td,
            TEMP=td,
            TMPDIR=td,
            OFFERNOTE_DB=str(Path(td) / "work.sqlite3"),
            OFFERNOTE_API_KEY="",
            OFFERNOTE_REDIS_URL="",
            OFFERNOTE_MCP_URL="",
        )
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel=os.getenv("OFFERNOTE_BROWSER") or None)
            try:
                report = run(browser)
            finally:
                browser.close()
    Path(__file__).with_name("format-results.json").write_text(
        json.dumps(report, ensure_ascii=False, separators=(",", ":")) + "\n",
        encoding="utf8",
        newline="\n",
    )
