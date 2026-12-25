"""Public offline contracts for the hybrid index, replay, judge and transcript review."""

from copy import deepcopy
import json
import random
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app import judge, memory, transcripts
from app.retrieval import QuestionBank, practice_question
from app.turns import assess
from workflow_fixtures import prepared, session, submit


def test_retrieval_contract(client):
    index = QuestionBank("lsa")
    assert len(index.cards) == 120 and len({c.id for c in index.cards}) == 120
    assert index.rank(" ") == []
    hits = index.rank("BM25 RRF 关键词召回和向量融合", limit=8)
    assert any(h["scenario"] == "双路融合" for h in hits[:3])
    assert all(
        h["score"] == round(sum(1 / (20 + r) for r in h["ranks"].values()), 6)
        for h in hits
    )
    assert index.rank("BM25", exclude=[c.id for c in index.cards]) == []
    assert practice_question("素描画展", hits) is None
    assert practice_question("如何用 BM25 做融合", hits)["scenario"] == "双路融合"
    for mode in ("dense", "hybrid", "bm25"):
        result = client.get(
            "/api/library", params={"q": "Redis", "mode": mode, "limit": 3}
        ).json()
        assert len(result["results"]) == 3 and result["mode"] == mode
        assert all(c["id"] for c in result["results"])
    assert (
        client.get("/api/library", params={"q": "Redis", "limit": 100}).status_code
        == 422
    )


def test_freeze_unique_cards_no_unrelated_prompt(client):
    w = client.post("/api/practice").json()
    s = session(client, w)
    assert "键盘" not in s["questions"][0]["text"]
    cards = s["plan"]["candidates"]
    assert set(cards) == {t["id"] for t in s["topics"]}
    ids = [c["id"] for rows in cards.values() for c in rows]
    assert len(ids) == len(set(ids)) > 0
    assert all(
        len({c["scenario"] for c in rows}) == len(rows) <= 3 for rows in cards.values()
    )


def test_opt_in_followups_never_cross_material_or_workspace(client):
    w = prepared(client)
    s = session(client, w)
    s = submit(client, w, s)
    s = submit(client, w, s, 1)
    base = "/api/workspaces/" + w["id"]
    item = client.get(base).json()
    assert s["status"] == "completed"
    ids = [q["id"] for q in s["questions"]]
    url = base + "/sessions/" + s["id"] + "/feedback/"
    body = dict(value="keep", expected_revision=item["revision"])
    assert client.put(url + ids[0], json=body).status_code == 409
    assert not memory.collect(item, s)[0]["approved"]
    item = client.put(url + ids[1], json=body).json()
    assert client.put(url + ids[1], json=body).status_code == 409
    cards = memory.collect(item, s)
    assert len(cards) == 1 and cards[0]["approved"]
    assert memory.collect({**item, "id": "another"}, s) == []
    for patch in [
        {"mode": "live"},
        {"material_fingerprint": "changed"},
        {"demonstration": True},
    ]:
        assert not memory.collect(item, {**s, **patch})
    active = session(client, item)
    # The planner prefers unseen cards on the next run. Replay the *same* opening prompt
    # to isolate feedback from selection drift, as in benchmarks/reuse.py.
    store = client.app.state.store
    replay = store.get(item["id"])
    replay["sessions"][-1]["questions"][0]["text"] = s["questions"][0]["text"]
    store.save(replay, replay["revision"])
    resumed = submit(client, item, active)
    assert resumed["trace"][-1]["reused"] == ids[1]
    assert resumed["questions"][-1]["origin_id"] == ids[1]
    assert resumed["questions"][-1]["id"] != ids[1]
    denied = deepcopy(resumed)
    denied["turns"][0]["answer"] += " 我没有参与后续开发。"
    assert memory.candidate(denied) == (None, None)
    s["trace"] = [{"exposed": ids[1]}] * 5
    assert not memory.collect({**item, "sessions": [s]}, s)


def test_judge_compares_on_host_and_rejects_unsupported_inputs(client, monkeypatch):
    seen = []

    def worker(body, inputs):
        seen.append(inputs)
        return {
            "results": [
                {"status": "ok", "stdout": "6\n", "ms": 1},
                {"status": "ok", "stdout": "100", "ms": 1},
            ]
        }

    monkeypatch.setattr(judge, "worker", worker)
    data = {"language": "python", "problem": "peak", "source": "print(6)"}
    result = client.post("/api/submissions", json=data).json()
    assert (
        len(seen[0]) == 13
        and result["verdict"] == "wrong_answer"
        and result["passed"] == 1
    )
    assert (
        client.post("/api/submissions", json={**data, "language": "sh"}).status_code
        == 422
    )
    assert (
        client.post(
            "/api/submissions", json={**data, "source": "a" * 16001}
        ).status_code
        == 422
    )
    assert len(seen) == 1


def test_judge_has_no_unisolated_fallback(monkeypatch):
    monkeypatch.setattr(judge.shutil, "which", lambda _: None)
    with pytest.raises(HTTPException, match="Docker"):
        judge.worker(
            judge.Submission(language="python", problem="peak", source="print(6)"),
            ["1 1\n0"],
        )


def test_docker_isolation_command(monkeypatch):
    monkeypatch.setattr(judge.shutil, "which", lambda _: "docker")

    def run(cmd, **options):
        assert {
            "--network=none",
            "--read-only",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--user=65534:65534",
            "--memory=384m",
            "--pids-limit=64",
            "--pull=never",
        } <= set(cmd)
        assert cmd[-1] == judge.IMAGE
        assert set(json.loads(options["input"])) == {"source", "language", "inputs"}
        assert not options.get("shell")
        return SimpleNamespace(returncode=0, stdout=b'{"results":[]}')

    monkeypatch.setattr(judge.subprocess, "run", run)
    assert judge.worker(
        judge.Submission(language="cpp", source="int main(){}", problem="trend"), []
    ) == {"results": []}


def test_reference_solvers_against_exhaustive_small_inputs():
    rng = random.Random(100)
    for size in range(1, 17):
        values = [rng.randrange(-3, 4) for _ in range(size)]
        windows = [values[i:j] for i in range(size) for j in range(i + 1, size + 1)]
        for k in range(1, size + 1):
            assert judge.solve("peak", values, k) == max(
                sum(a) for a in windows if len(a) == k
            )
        assert judge.solve("trend", values, 1) == max(
            len(a) for a in windows if sorted(a) == a
        )
        assert judge.solve("unique", values, 1) == max(
            len(a) for a in windows if len(set(a)) == len(a)
        )


def test_transcript_parse_review_and_delete(client, monkeypatch):
    w = prepared(client)
    path = "/api/workspaces/" + w["id"] + "/reviews"
    text = "[00:01] 面试官：为什么使用 BM25？\n候选人：用于专有名词。\n比如具体型号。\nQ: 你如何评估？"
    res = client.post(path, json={"text": text})
    review = res.json()["reviews"][0]
    assert review["answered"] == 1 and review["turns"][1]["answer"] == ""
    assert review["turns"][0]["practice"]["scenario"] == "双路融合"
    assert "具体型号" in review["turns"][0]["answer"]
    for bad in ["A: hello", "Q: \nA: user", "Q:hello\n" * 31]:
        assert client.post(path, json={"text": bad}).status_code == 422
    monkeypatch.setattr(
        client.app.state.engine,
        "call",
        lambda *args: {
            "tips": [{"number": 1, "quote": "不存在的原文", "advice": "完善示例"}]
        },
    )
    assert client.post(path, json={"text": text, "mode": "live"}).status_code == 502
    assert not client.delete(path + "/" + review["id"]).json()["reviews"]


def test_mcp_preview_no_persistence_no_unconfigured_requests(client, monkeypatch):
    path = "/api/transcripts/preview"
    body = {"meeting_id": "sample"}
    for url in (
        "",
        "http://external.invalid/mcp",
        "https://x:secret@other.invalid",
        "https://other.invalid?key=123",
    ):
        monkeypatch.setenv("OFFERNOTE_MCP_URL", url)
        response = client.post(path, json=body)
        assert response.status_code == 503 and "secret" not in response.text

    async def simulated(meeting_id):
        assert meeting_id == "sample"
        return "Q: 项目问题\nA: 回答"

    monkeypatch.setattr(transcripts, "pull", simulated)
    before = client.app.state.store.list()
    assert client.post(path, json=body).json() == {"text": "Q: 项目问题\nA: 回答"}
    assert client.app.state.store.list() == before
    assert (
        client.post(path, json={"meeting_id": "http://other.invalid"}).status_code
        == 422
    )


def test_turn_assessment_requires_exact_evidence_and_degrades_on_failure():
    turn = {"answer": "我用接口回放验证变更", "question": {"text": "如何验证？"}}
    engine = SimpleNamespace(call=lambda *a: {"quote": "验证", "score": 3})
    assert assess(engine, "x", turn)["status"] == "verified"
    engine.call = lambda *a: {"quote": "缺失原文", "score": 4}
    assert assess(engine, "x", turn)["status"] == "unverified"
    engine.call = lambda *a: 1 / 0
    assert assess(engine, "x", turn)["status"] == "unavailable"
