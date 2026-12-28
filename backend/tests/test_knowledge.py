from io import BytesIO
import zipfile
import json

import httpx
import pytest
from app import freshness, knowledge, knowledge_routes, retrieval
from app.files import extract_text
from app.passages import Layout, split_document, windows, pdf_paragraphs
from app.agent_tools import InterviewTools
from app.interview import new_session, demo_decision
from app.schemas import SessionInput
from workflow_fixtures import prepared


SAMPLE = (
    "# 结算\n分片提交失败时保留旧分片，核对业务编号再重试。\n"
    "## 每日故障\n| 类型 | 告警上限 |\n| 超时 | 6 次 |\n\f"
    "| 类型 | 告警上限 |\n| 回退 | 7 次 |\n"
    "图 2 错误集中在高峰时段。\n只统计启用告警的商户。"
)


def test_structure_and_windows():
    parts = split_document(SAMPLE)
    table = parts[1]
    assert (table.first, table.last) == (1, 2)
    assert table.chapter == "每日故障" and table.text.count("告警上限") == 1
    assert parts[2].kind == "caption" and "商户" in parts[2].text
    assert list(windows("abcdefgh", 4, 1)) == ["abcd", "defg", "gh"]
    with pytest.raises(ValueError):
        Layout(20, 20, 200)
    long = "| code | count |\n" + "\n".join(f"| doc{i} | 1 |" for i in range(80))
    chunks = split_document(long)
    assert len(chunks) > 1 and all(
        t.text.startswith("code | count\n") and len(t.text) <= 448 for t in chunks
    )
    assert (
        len(
            split_document(
                " | 标题 | 库存 |\n| 上海 | 93 |\f| 数值 | 日期 |\n| 3 | 11 |"
            )
        )
        == 2
    )


def test_word_has_heading_page_cells_and_description():
    buf = BytesIO()
    xml = """<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:wp="urn:test">
    <w:body><w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>排班表</w:t></w:r></w:p>
    <w:tbl><w:tr><w:tc><w:p><w:r><w:t>日班</w:t></w:r></w:p></w:tc>
    <w:tc><w:p><w:r><w:t>人均上限</w:t></w:r></w:p></w:tc></w:tr></w:tbl>
    <w:p><w:r><w:br w:type="page"/><wp:docPr descr="午间达到峰值"/></w:r></w:p>
    </w:body></w:document>"""
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", xml)
    text = extract_text("test.docx", buf.getvalue(), structured=True)
    parts = split_document(text)
    assert parts[0].chapter == "排班表" and "日班 | 人均上限" in parts[0].text
    assert parts[1].first == 2 and "午间达到峰值" in parts[1].text


def setup(client, monkeypatch):
    monkeypatch.setattr(knowledge, "encoder", lambda: None)
    item = prepared(client)
    path = f"/api/workspaces/{item['id']}/knowledge"
    upload = client.post(path, files={"file": ("manual.md", SAMPLE.encode())})
    assert upload.is_success, upload.text
    return path, item, upload.json()[0]


def test_scoped_upload_bm25_and_atomic_delete(client, monkeypatch):
    path, item, doc = setup(client, monkeypatch)
    assert doc["parents"] == 3 and doc["encoder"] == "bm25"
    again = client.post(path, files={"file": ("duplicate.md", SAMPLE.encode())})
    assert again.json() == [doc]
    assert (
        client.post(
            path, files={"file": ("manual.md", (SAMPLE + "更多文字").encode())}
        ).status_code
        == 409
    )
    assert client.post(path, files={"file": ("x.pdf", b"broken")}).status_code == 422
    another = prepared(client)
    url = f"/api/workspaces/{another['id']}/knowledge"
    assert client.get(url).json() == []
    assert client.delete(url + "/" + doc["id"]).status_code == 404
    assert (
        client.post(path + "/search", json={"q": "重试", "mode": "dense"}).status_code
        == 409
    )
    r = client.post(path + "/search", json={"q": "告警上限"})
    assert r.json()["mode"] == "bm25" and r.json()["results"][0]["kind"] == "table"
    assert client.delete(path.removesuffix("/knowledge")).is_success
    with client.app.state.store.connect() as db:
        assert not db.execute(
            "SELECT * FROM sources WHERE wid=?", (item["id"],)
        ).fetchall()


def test_answer_checks_source_ordinal_quote_and_changed_documents(client, monkeypatch):
    path, _, doc = setup(client, monkeypatch)
    body = {"q": "分片提交失败"}
    result = client.post(path + "/search", json=body).json()
    payload = {**body, "mode": "hybrid", "stamp": result["stamp"]}
    assert client.post(path + "/answer", json=payload).status_code == 422
    payload.update(consent=True)
    claim = {"source": 1, "text": "再次检查编号。", "quote": "核对业务编号再重试"}
    captured = []

    def model(w, m, stage, context, schema, demo):
        captured.append(context)
        return {"claims": [claim]}

    monkeypatch.setattr(client.app.state.engine, "call", model)
    assert client.post(path + "/answer", json=payload).json()["claims"] == [claim]
    assert set(captured[0]) == {"question", "evidence"}
    for field, wrong in [("source", 3), ("quote", "未出现的依据")]:
        saved = claim[field]
        claim[field] = wrong
        assert client.post(path + "/answer", json=payload).status_code == 502
        claim[field] = saved
    client.delete(path + "/" + doc["id"])
    assert client.post(path + "/answer", json=payload).status_code == 409
    assert len(captured) == 3


def test_interview_sources_are_explicit_and_frozen(client, monkeypatch):
    path, item, doc = setup(client, monkeypatch)
    engine = client.app.state.engine
    assert "sources" not in new_session(engine, item, SessionInput(), [])["plan"]
    q = "高峰时段"
    result = client.post(path + "/search", json={"q": q}).json()
    monkeypatch.setattr(
        engine, "call", lambda *args: demo_decision(engine, args[3]["session"])
    )
    s = new_session(
        engine,
        item,
        SessionInput(
            mode="live",
            selected_sources={"q": q, "stamp": result["stamp"], "mode": "hybrid"},
        ),
        [],
    )
    client.delete(path + "/" + doc["id"])
    out = InterviewTools(engine, s).invoke(
        "read_material_evidence", {"topic_id": s["current_topic_id"]}
    )
    assert "高峰时段" in out and "manual.md" not in out


@pytest.mark.parametrize(
    "q", ["example@example.net", "C:/Users/name", "sk-examplesecret", "138 1234 5678"]
)
def test_sensitive_search_refused_before_io(q, monkeypatch):
    monkeypatch.setattr(
        freshness, "request", lambda *a, **kw: pytest.fail("unexpected network")
    )
    with pytest.raises(freshness.HTTPException):
        freshness.docs(None, q)


def test_verify_only_user_query_expiration_and_domains(client, monkeypatch):
    path, item, _ = setup(client, monkeypatch)
    requests = []

    def fetch(_, method, url, **kwargs):
        requests.append(kwargs["json"])
        return {
            "results": [
                {"url": "https://docs.python.org/3/", "content": "示例文档片段abc"},
                {"url": "https://docs.python.org.invalid/", "content": "x"},
                {"url": "javascript:alert()", "content": "x"},
            ]
        }

    monkeypatch.setattr(freshness, "request", fetch)
    q = {
        "q": "Python 最近的版本有哪些值得关注的新特性，请核对官方文档？",
        "consent": True,
        "mode": "tavily",
    }
    assert client.post(path + "/verify", json={**q, "resume": "x"}).status_code == 422
    res = client.post(path + "/verify", json=q).json()
    assert len(res["results"]) == 1 and requests[0]["query"] == q["q"]
    assert item["resume"] not in json.dumps(requests, ensure_ascii=False)
    payload = {**q, "stamp": res["stamp"]}
    assert (
        client.post(path + "/answer", json={**payload, "q": "different"}).status_code
        == 409
    )
    monkeypatch.setattr(knowledge_routes, "monotonic", lambda: 1e15)
    assert client.post(path + "/answer", json=payload).status_code == 409


def test_pypi_and_throttle():
    def handler(request):
        if request.url.host == "pypi.org":
            return httpx.Response(
                200,
                json={
                    "info": {"version": "3.0.0"},
                    "urls": [{"upload_time_iso_8601": "2025-03-04"}],
                },
            )
        return httpx.Response(429)

    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        assert "3.0.0" in freshness.package(http, "sample-package")[0]["text"]
        with pytest.raises(freshness.HTTPException) as error:
            freshness.docs(http, "Python version")
        assert error.value.status_code == 429


def test_failed_embedding_falls_back_to_keywords(monkeypatch):
    bank = retrieval.bank()

    def fail(_):
        raise ValueError("model failed")

    monkeypatch.setattr(bank.encoder, "query", fail)
    assert bank.search("RAG")["mode"] == "bm25"
    with pytest.raises(retrieval.EncodingError):
        bank.search("RAG", mode="dense")


def test_scope_limits_lookup_snapshot_and_confirmation(client, monkeypatch):
    path, item, doc = setup(client, monkeypatch)
    upload = client.post(
        path,
        files={
            "file": (
                "second.md",
                "分片提交失败要向另一个项目组报告，禁止套用其他手册。".encode(),
            )
        },
    )
    assert len(upload.json()) == 2
    query = {"q": "分片提交失败", "source_id": doc["id"]}
    response = client.post(path + "/search", json=query).raise_for_status().json()
    assert {hit["name"] for hit in response["results"]} == {"manual.md"}
    request = dict(query, stamp=response["stamp"], consent=True)
    # An identical first result alone cannot authorize a broader query or public search.
    assert (
        client.post(path + "/answer", json=dict(request, source_id=None)).status_code
        == 409
    )
    assert (
        client.post(
            path + "/verify", json=dict(query, mode="pypi", consent=True)
        ).status_code
        == 422
    )
    assert (
        client.post(path + "/answer", json=dict(request, mode="tavily")).status_code
        == 422
    )
    engine = client.app.state.engine
    monkeypatch.setattr(
        engine, "call", lambda *args: demo_decision(engine, args[3]["session"])
    )
    live = new_session(
        engine,
        item,
        SessionInput(
            mode="live", selected_sources={**query, "stamp": response["stamp"]}
        ),
        [],
    )
    assert live["plan"]["sources"] == response["results"]
    foreign = client.post("/api/workspaces", json={"name": "隔离工作区"}).json()
    assert (
        client.post(
            f"/api/workspaces/{foreign['id']}/knowledge/search", json=query
        ).status_code
        == 409
    )
    assert client.delete(path + "/" + doc["id"]).is_success
    assert client.post(path + "/answer", json=request).status_code == 409


def test_tavily_account_only_on_explicit_retry(client, monkeypatch):
    from app.config import public_settings

    path, _, _ = setup(client, monkeypatch)
    headers = []

    def fetch(_, method, url, **kwargs):
        assert url == "https://api.tavily.com/search"
        headers.append(kwargs["headers"])
        if "Authorization" not in kwargs["headers"]:
            raise freshness.HTTPException(429, "limited")
        return {"results": []}

    monkeypatch.setattr(freshness, "request", fetch)
    monkeypatch.setenv("OFFERNOTE_TAVILY_API_KEY", "fixture-value")
    assert public_settings()["tavily_configured"]
    assert "fixture-value" not in repr(public_settings())
    q = {"q": "FastAPI lifespan", "mode": "tavily", "consent": True}

    def post(**overrides):
        return client.post(path + "/verify", json={**q, **overrides})

    assert post().status_code == 429
    assert headers == [{"X-Tavily-Access-Mode": "keyless"}]
    assert post(use_account="true").status_code == 422
    assert post(use_account=True, mode="pypi").status_code == 422
    assert post(use_account=True).status_code == 200
    assert headers[-1] == {"Authorization": "Bearer fixture-value"}
    monkeypatch.delenv("OFFERNOTE_TAVILY_API_KEY")
    assert post(use_account=True).status_code == 409
    assert len(headers) == 2


def test_pdf_joins_cjk_wraps_without_absorbing_labels_or_table_cells():
    head = "变更前先选取相同时间段的用户请求，确认分词器将型号中的"
    tail = "连字符切断。"
    assert pdf_paragraphs(head + "\n" + tail) == head + tail
    assert pdf_paragraphs("标题\n" + tail) == "标题\n" + tail
    for before, after in [
        (head, "第2节 检索对照"),
        (head, "图 1 灰度趋势"),
        (head, "阶段      指标       口径"),
        (head, " 小标题"),
        (head, "\n新段落"),
        (head, "Latency"),
        (head + "。", tail),
        ("图 2 " + head, tail),
        ("指标         " + head, tail),
    ]:
        page = before + "\n" + after
        assert pdf_paragraphs(page) == page
