"""Offline acceptance test against the built React app and a disposable ASGI server."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import socket
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep

from playwright.sync_api import expect, sync_playwright
import uvicorn

ROOT = Path(__file__).resolve().parents[1]


@contextmanager
def local_workbench():
    if not (ROOT / "frontend/dist/index.html").exists():
        raise SystemExit("Run npm run build --prefix frontend first")
    with (
        TemporaryDirectory(prefix="offernote-browser-") as tmp,
        socket.socket() as listener,
    ):
        os.environ.update(
            TMPDIR=tmp,
            TMP=tmp,
            TEMP=tmp,
            OFFERNOTE_DB=str(Path(tmp) / "test.sqlite3"),
            OFFERNOTE_API_KEY="",
            OFFERNOTE_MODEL="",
            OFFERNOTE_BASE_URL="",
            OFFERNOTE_MCP_URL="",
            OFFERNOTE_REDIS_URL="",
        )
        sys.path.insert(0, str(ROOT / "backend"))
        from app.main import app

        listener.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{listener.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(app, log_level="error"))
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = monotonic() + 10
            while not server.started:
                if not thread.is_alive() or monotonic() >= deadline:
                    raise RuntimeError("Could not start test server")
                sleep(0.02)
            yield url
        finally:
            server.should_exit = True
            thread.join(timeout=10)


def exercise(page, url):
    def click(label):
        page.get_by_role("button", name=label, exact=True).click()

    page.set_default_timeout(15000)
    page.goto(url, wait_until="domcontentloaded")
    click("离线练习")
    page.get_by_label("面试题目数量").select_option("4")
    click("开始本轮面试")
    editor = page.locator("#answer")
    for i in range(1, 5):
        editor.fill(f"第{i}轮，按手册版本核对引用，并验证旧记录是否已经下线。")
        with page.expect_response("**/answers") as answer:
            click("提交回答")
        data = answer.value.json()["sessions"][-1]
        assert data["mode"] == "demo" and len(data["turns"]) == i
        if i < 4:
            expect(editor).to_have_value("")
    click("查看本轮复盘")
    trace = page.locator(".agent-decision-list")
    expect(trace.locator("article")).to_have_count(5)
    trace.locator("summary").first.click()
    expect(trace).to_contain_text("主题参数")
    expect(trace).to_contain_text("离线规则")
    with page.expect_download() as download:
        page.get_by_role("link", name="导出决策 JSON").click()
    file = download.value
    assert file.suggested_filename == "offernote-trace.json"
    exported = file.path().read_text(encoding="utf8")
    assert len(json.loads(exported)["steps"]) == 5
    assert "手册版本" not in exported and data["id"] not in exported
    page.locator(".turn-card summary").nth(1).click()
    with page.expect_response("**/feedback/*") as feedback:
        click("允许复用")
    assert (
        feedback.value.ok
        and "keep" in feedback.value.json()["sessions"][-1]["feedback"].values()
    )
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.body.scrollWidth <= window.innerWidth")
    click("项目题库")
    for label in ("关键词", "向量", "混合检索"):
        click(label)
        expect(page.locator(".question-list button").first).to_be_visible(timeout=15000)
    click("实战复盘")
    page.get_by_label("面试逐字稿").fill(
        "问：你如何评估检索？\n答：统计标注样本的召回率。\n问：怎么处理重复文档？"
    )
    click("生成复盘")
    expect(page.locator(".transcript-pair")).to_have_count(2)
    expect(page.locator(".transcript-pair").last).to_contain_text("待补答")
    assert page.evaluate("document.body.scrollWidth <= window.innerWidth")
    page.reload(wait_until="domcontentloaded")
    expect(
        page.get_by_role("combobox", name="切换工作区").locator("option:checked")
    ).to_have_text("离线练习 · Agent 开发")
    click("实战复盘")
    expect(page.locator(".transcript-pair")).to_have_count(2)


if __name__ == "__main__":
    with local_workbench() as url, sync_playwright() as play:
        browser = play.chromium.launch(channel=os.getenv("OFFERNOTE_BROWSER") or None)
        try:
            page = browser.new_page(viewport={"width": 1440, "height": 980})
            errors = []
            page.on("pageerror", lambda err: errors.append(str(err)))
            page.on(
                "response",
                lambda r: errors.append((r.url, r.status)) if r.status >= 400 else None,
            )
            exercise(page, url)
            assert not errors, errors
        finally:
            browser.close()
    print(
        "PASS: four turns, tool trace, feedback, three search modes, local review, mobile and reload."
    )
