"""Offline acceptance test against the built React app and a disposable ASGI server."""

import argparse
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


def open_practice(page, url, *, check_startup=False):
    page.set_default_timeout(15000)
    if check_startup:
        # Keep the first workspace pending after settings arrive, even on fast runners.
        pending = []
        endpoint = "**/api/workspaces/demo-development"
        page.route(endpoint, pending.append, times=1)
        with page.expect_request(endpoint):
            page.goto(url, wait_until="domcontentloaded")
        expect(page.get_by_role("status")).to_contain_text("正在加载工作区")
        expect(page.get_by_role("button", name="离线练习", exact=True)).to_have_count(0)
        pending[0].continue_()
    else:
        page.goto(url, wait_until="domcontentloaded")
    with page.expect_response("**/api/practice") as created:
        page.get_by_role("main").get_by_role(
            "button", name="离线练习", exact=True
        ).click()
    assert created.value.status == 201, created.value.status
    expect(page.get_by_label("面试题目数量")).to_be_visible()


def exercise(page, url):
    def click(label):
        page.get_by_role("button", name=label, exact=True).click()

    open_practice(page, url, check_startup=True)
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
    with page.expect_response("**/api/library") as first_search:
        click("项目题库")
    assert first_search.value.ok
    for label, mode in (("关键词", "bm25"), ("向量", "dense"), ("混合检索", "hybrid")):
        with page.expect_response("**/api/library") as result:
            click(label)
        assert result.value.ok and result.value.request.method == "POST"
        assert result.value.json()["mode"] == mode
        expect(page.locator(".question-list button").first).to_be_visible(timeout=15000)
    claim = page.get_by_label("按项目经历检索")
    with page.expect_response("**/api/library") as result:
        claim.select_option(index=1)
    assert (
        result.value.request.post_data_json["q"]
        == data["snapshot"]["analysis"]["claims"][0]["quote"][:1800].strip()
    )
    assert "?" not in result.value.url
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


def exercise_judge(page, url):
    """Use the real local Docker judge, with one fixed set of cases across languages."""
    sys.path.insert(0, str(ROOT / "benchmarks"))
    from judge import PEAK

    open_practice(page, url)
    page.get_by_role("button", name="代码判题", exact=True).click()
    code = page.get_by_label("源代码")
    code.fill("print(0)")
    with page.expect_response("**/submissions", timeout=50000) as attempt:
        page.get_by_role("button", name="提交判题").click()
    first = attempt.value.json()
    assert first["verdict"] == "wrong_answer", first
    expect(page.locator(".judge-note")).to_contain_text("答案有误")
    page.get_by_label("编程语言").select_option("javascript")
    code.fill(PEAK["javascript"])
    with page.expect_response("**/submissions", timeout=50000) as retry:
        page.get_by_role("button", name="复跑上组用例").click()
    fixed = retry.value.json()
    assert fixed["seed"] == first["seed"] == retry.value.request.post_data_json["seed"]
    assert fixed["verdict"] == "accepted" and fixed["passed"] == fixed["total"] == 13
    expect(page.locator(".judge-note")).to_contain_text("通过全部用例")
    expect(page.locator(".judge-note")).to_contain_text(str(fixed["seed"]))
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.body.scrollWidth <= window.innerWidth")
    page.get_by_role("button", name="持续增长区间").click()
    expect(page.get_by_role("button", name="复跑上组用例")).to_have_count(0)


if __name__ == "__main__":
    args = argparse.ArgumentParser()
    args.add_argument(
        "--judge", action="store_true", help="Check the local Docker judge in a browser"
    )
    judge_only = args.parse_args().judge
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
            if judge_only:
                exercise_judge(page, url)
            else:
                exercise(page, url)
            assert not errors, errors
        except Exception:
            if errors:
                print("Browser or HTTP errors:", errors)
            raise
        finally:
            browser.close()
    print(
        "PASS: rejected answer, cross-language replay, 13 accepted cases and mobile layout."
        if judge_only
        else "PASS: four turns, tool trace, feedback, three search modes, local review, mobile and reload."
    )
