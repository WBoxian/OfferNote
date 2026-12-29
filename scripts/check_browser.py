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
            OFFERNOTE_TAVILY_API_KEY="",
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
        page.get_by_role("button", name="岗位要求", exact=True).click()
        expect(page.locator(".manuscript")).to_contain_text("岗位要求")
        page.get_by_role("button", name="项目简历", exact=True).click()
        page.get_by_label("准备笔记").fill("prep-local-only")
        page.get_by_role("button", name="模型与设置", exact=True).click()
        expect(page.get_by_label("模型 ID", exact=True)).to_have_value("gpt-6-luna")
        expect(
            page.get_by_text("LangChain / LangGraph · ReAct", exact=False)
        ).to_be_visible()
        page.get_by_role("button", name="准备概览", exact=True).click()
        expect(page.get_by_label("准备笔记")).to_have_value("prep-local-only")
    else:
        page.goto(url, wait_until="domcontentloaded")
    with page.expect_response("**/api/practice") as created:
        page.get_by_role("main").get_by_role(
            "button", name="离线练习", exact=True
        ).click()
    assert created.value.status == 201, created.value.status
    expect(page.get_by_label("面试题目数量")).to_be_visible()


def check_widths(page):
    for width in (320, 360, 390, 568, 768, 861, 1024, 1280, 1536):
        page.set_viewport_size({"width": width, "height": 844})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (
            width
        )
    page.set_viewport_size({"width": 390, "height": 844})


def check_sources(page):
    def click(label):
        page.get_by_role("button", name=label, exact=True).click()

    click("项目资料")
    upload = page.get_by_label("上传项目资料")
    document = "# 灰度手册\n检索服务连接池耗尽时，先暂停新批次，观察剩余请求。\n\n超过三分钟则转到备用检索。".encode(
        "utf8"
    )
    with page.expect_response(
        lambda r: r.url.endswith("/knowledge") and r.request.method == "POST"
    ) as saved:
        upload.set_input_files(
            {"name": "guide.md", "mimeType": "text/markdown", "buffer": document}
        )
    assert saved.value.ok
    upload.set_input_files(
        {
            "name": "other.md",
            "mimeType": "text/markdown",
            "buffer": "连接池耗尽时，记录客户端版本。".encode(),
        }
    )
    scope = page.get_by_label("限定资料")
    scope.select_option(label="guide.md")
    page.get_by_label("资料问题").fill("连接池耗尽")
    with page.expect_response("**/knowledge/search") as matched:
        click("查原文")
    assert matched.value.ok
    hit = page.locator(".source-result").first
    expect(hit).to_contain_text("暂停新批次")
    expect(hit).to_contain_text("guide.md")
    assert matched.value.request.post_data_json["source_id"] == scope.input_value()
    assert page.locator(".source-result").count() == 1
    expect(page.get_by_role("button", name="配置模型后核对回答")).to_be_visible()
    check_widths(page)
    page.get_by_label("资料问题").fill("新问题")
    expect(hit).to_have_count(0)
    page.once("dialog", lambda d: d.accept())
    click("移除 guide.md")
    expect(scope).to_have_count(0)
    page.once("dialog", lambda d: d.accept())
    click("移除 other.md")
    expect(page.locator(".source-file")).to_have_count(0)
    click("实时核实")
    public = page.get_by_label("公开问题")
    expect(public).to_have_value("")
    public.fill("fastapi")
    click("官方文档")
    expect(public).to_have_value("")

    # Stub the public adapter. No request ever travels beyond the test server.
    def limited(route):
        assert route.request.post_data_json == {
            "q": "FastAPI lifespan",
            "mode": "tavily",
            "consent": True,
        }
        route.fulfill(status=429, json={"detail": "请求限流，请核对官方文档。"})

    page.route("**/knowledge/verify", limited, times=1)
    public.fill("FastAPI lifespan")
    click("联网核实")
    expect(page.get_by_role("alert")).to_contain_text("请求限流")
    expect(public).to_have_value("FastAPI lifespan")
    direct = page.get_by_role("link", name="FastAPI")
    expect(direct).to_have_attribute("href", "https://fastapi.tiangolo.com/")
    expect(direct).to_have_attribute("rel", "noopener noreferrer")
    expect(page.get_by_role("button", name="用 Tavily 账号重查")).to_have_count(0)
    expect(hit).to_have_count(0)


def exercise(page, url):
    def click(label):
        page.get_by_role("button", name=label, exact=True).click()

    sent = []
    page.on("request", lambda r: sent.append(r.url + (r.post_data or "")))
    open_practice(page, url, check_startup=True)
    page.get_by_label("面试题目数量").select_option("4")
    click("开始本轮面试")
    editor = page.locator("#answer")
    for i in range(1, 5):
        text = f"第{i}轮，按手册版本核对引用，并验证旧记录是否已经下线。"
        editor.fill(text)
        if i == 1:
            editor.click()
            editor.press("ControlOrMeta+a")
            click("保留选中原话")
            expect(page.locator(".answer-mark")).to_contain_text(text)
            click("取消保留原话")
            editor.click()
            editor.press("ControlOrMeta+a")
            click("保留选中原话")
            editor.fill("修改原话")
            expect(page.locator(".answer-mark")).to_have_count(0)
            editor.fill(text)
            editor.click()
            editor.press("ControlOrMeta+a")
            click("保留选中原话")
            check_widths(page)
            page.set_viewport_size({"width": 1440, "height": 980})
        with page.expect_response("**/answers") as answer:
            click("提交回答")
        data = answer.value.json()["sessions"][-1]
        assert data["mode"] == "demo" and len(data["turns"]) == i
        assert data["turns"][-1].get("retained_quote") == (text if i == 1 else None)
        if i < 4:
            expect(editor).to_have_value("")
    click("查看本轮复盘")
    expect(page.locator(".review-summary-text")).to_contain_text("本场不评分")
    expect(page.locator(".turn-card .answer-mark")).to_contain_text("第1轮")
    note = page.get_by_label("复盘笔记")
    note.fill("review-local-only")
    click("记入笔记")
    excerpt = note.input_value()
    assert "第 1 题" in excerpt and "第1轮" in excerpt
    click("记入笔记")
    expect(note).to_have_value(excerpt)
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
    page.locator(".turn-card > summary").nth(1).click()
    with page.expect_response("**/feedback/*") as feedback:
        click("允许复用")
    assert (
        feedback.value.ok
        and "keep" in feedback.value.json()["sessions"][-1]["feedback"].values()
    )
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.body.scrollWidth <= window.innerWidth")
    click("打开导航")
    page.keyboard.press("Escape")
    expect(page.get_by_role("dialog", name="工作台导航")).to_be_hidden()
    click("打开导航")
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
    check_sources(page)
    click("打开导航")
    click("实战复盘")
    page.get_by_label("面试逐字稿").fill(
        "问：你如何评估检索？\n答：统计标注样本的召回率。\n问：怎么处理重复文档？"
    )
    click("生成复盘")
    expect(page.locator(".transcript-pair")).to_have_count(2)
    expect(page.locator(".transcript-pair").last).to_contain_text("待补答")
    assert page.evaluate("document.body.scrollWidth <= window.innerWidth")
    page.reload(wait_until="domcontentloaded")
    expect(page.get_by_label("准备笔记")).to_have_value("")
    click("打开导航")
    expect(
        page.get_by_role("combobox", name="切换工作区").locator("option:checked")
    ).to_have_text("离线练习 · Agent 开发")
    click("实战复盘")
    expect(page.locator(".transcript-pair")).to_have_count(2)
    click("打开导航")
    click("复盘与复练")
    expect(note).to_have_value(excerpt)
    click("打开导航")
    page.get_by_role("combobox", name="切换工作区").select_option("demo-development")
    expect(page.get_by_label("准备笔记")).to_have_value("prep-local-only")
    click("编辑材料")
    resume = page.get_by_label("简历原文")
    original = resume.input_value()
    resume.fill("个人副本 " + original)
    with page.expect_response("**/api/workspaces") as copied:
        click("存为个人副本")
    assert copied.value.status == 201 and not copied.value.json()["demo_role"]
    expect(page.get_by_text("示例保持原样", exact=False)).to_be_visible()
    click("保存并分析")
    expect(page.locator(".preparation-results")).to_be_visible()
    assert page.evaluate("document.body.scrollWidth <= window.innerWidth")
    click("打开导航")
    page.get_by_role("combobox", name="切换工作区").select_option("demo-development")
    click("编辑材料")
    expect(resume).to_have_value(original)
    # A denied Storage API must not look like a backend outage or lose a draft silently.
    page.add_init_script("""
      Object.defineProperty(window, 'localStorage', { get() {
        throw new DOMException('Blocked for this site', 'SecurityError')
      }})
    """)
    page.set_viewport_size({"width": 1280, "height": 900})
    page.reload()
    draft = page.get_by_label("准备笔记")
    expect(page.get_by_text("仅本页暂存")).to_be_visible()
    draft.fill("local-only-when-storage-is-blocked")
    expect(page.get_by_role("alert")).to_contain_text("离开前复制笔记")
    page.once("dialog", lambda dlg: dlg.dismiss())
    click("模拟面试")
    expect(draft).to_have_value("local-only-when-storage-is-blocked")
    page.once("dialog", lambda dlg: dlg.accept())
    click("模拟面试")
    expect(draft).to_have_count(0)
    assert not any("local-only" in request for request in sent)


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
            if not judge_only:
                # Exactly one 429 is deliberately injected into the public lookup.
                expected = [
                    e
                    for e in errors
                    if isinstance(e, tuple)
                    and e[0].endswith("/knowledge/verify")
                    and e[1] == 429
                ]
                assert len(expected) == 1, errors
                errors.remove(expected[0])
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
        else "PASS: four turns, retained quotes, trace, notes, files, three search modes, 429 and storage fallbacks, nine widths."
    )
