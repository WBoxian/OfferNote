"""Keep denominators, excluded controls and the paid runner's fail-closed behavior testable."""

import json
from pathlib import Path
import sys
from types import SimpleNamespace as Obj

import pytest

HERE = Path(__file__).resolve().parents[2] / "benchmarks"
sys.path.insert(0, str(HERE))
from live import tool_audit  # noqa: E402
from meter import BILLION, MODEL, Meter, charge  # noqa: E402
from score import branch, check_tools, correct, decision_checks, end_to_end, read, score  # noqa: E402
from scenarios import INDIRECT, materials, profiles, scripted_answer, workflows  # noqa: E402


def test_all_pairs_are_accepted_as_input_by_the_api(tmp_path):
    from fastapi.testclient import TestClient
    from app.main import create_app

    cases = profiles() + workflows()
    for field in ("job", "resume"):
        assert len({materials(rows)[field] for rows in cases}) == len(cases) == 100
    with TestClient(create_app(str(tmp_path / "examples.sqlite3"))) as client:
        for pair in cases:
            source = client.post(
                "/api/workspaces", json={"name": "模拟面试", "role": pair[0]["role"]}
            ).json()
            path = "/api/workspaces/" + source["id"]
            client.put(path + "/materials", json=materials(pair)).raise_for_status()
            client.post(path + "/analyze", json={"mode": "demo"}).raise_for_status()


def test_workflows_use_the_question_then_an_indirect_boundary_signal():
    for n, rows in enumerate(workflows(), 21):
        for row in rows:
            q = dict(
                source_quote=row["resume"][4:25],
                topic=row["topic"],
                text="能介绍一下你的工作吗？",
                follow_up_depth=0,
            )
            assert scripted_answer(n, rows, 0, q) == row["first"]
            assert scripted_answer(n, rows, 1, q) in INDIRECT
            assert (
                scripted_answer(n, rows, 3, {**q, "follow_up_depth": 1}) == row["more"]
            )


def test_tool_audit_distinguishes_raw_arguments_and_execution():
    calls = [
        ("read_material_evidence", '{"topic_id":"B"}'),
        ("read_material_evidence", '{"topic_id":"A"}'),
        ("read_material_evidence", '{"topic_id":"B","unexpected":true}'),
        ("read_material_evidence", '{"topic_id":"C"}'),
        ("read_material_evidence", "not-json"),
    ]
    current = {"topics": [{"id": "A"}, {"id": "B"}], "trace": [{"topic_id": "B"}]}
    results = tool_audit(calls, current)
    assert [r["schema"] for r in results] == [True, True, False, True, False]
    assert [r["in_session"] for r in results] == [True, True, False, False, False]
    assert [r["target"] for r in results] == [True, False, False, False, False]
    metrics = check_tools(
        {
            "current": "A",
            "tools": [
                dict(name="read_topic_history", origin="agent", topic="B", success=True)
            ],
        },
        "more",
    )
    assert (
        metrics["agent_executed"] == 1
        and metrics["agent_valid"] == 0
        and metrics["covered"] == 0
    )


def test_missing_prefix_and_errors_never_increase_success():
    opening = dict(
        current=None,
        target="A",
        action="switch_topic",
        tools=[],
        ms=700,
        usage=[[10, 0, 20]],
    )
    failed = {**opening, "error": "invalid"}
    result = branch([{"case": 1, "steps": {"open": failed}}])
    assert (
        result["planned_paths"] == 2
        and result["hits"] == 0
        and result["counts"]["errors"] == 1
    )
    assert result["counts"]["missing"] == 3
    step = {**opening, "current": "B"}
    assert not correct({**step, "closure": "budget"}, "stop")
    assert correct({**step, "closure": "knowledge_boundary"}, "stop")


def test_returning_the_wrong_topic_is_not_a_correct_tool_argument():
    step = {
        "current": "A",
        "target": "B",
        "tools": [
            dict(name="read_topic_history", origin="runtime", topic="A", success=True),
            dict(
                name="read_material_evidence", origin="agent", topic="A", success=True
            ),
        ],
    }
    metrics = check_tools(step, "stop")
    assert metrics["all_executed"] == 2 and metrics["all_valid"] == 1
    assert metrics["agent_valid"] == 0 and metrics["covered"] == 0
    step["tools"][1]["topic"] = "B"
    assert check_tools(step, "stop")["covered"] == 1


def test_meter_preserves_unknown_spend_before_restart(tmp_path):
    path = tmp_path / "billing.jsonl"
    client = Obj(_client=Obj(base_url="https://api.openai.com/v1"))
    params = dict(model=MODEL, max_output_tokens=800)
    calls = []

    def create(*_, **kw):
        calls.append(kw)
        raise TimeoutError()

    exhausted = Meter(path, 0.0001)
    with pytest.raises(RuntimeError, match="Budget"):
        exhausted.request(create, client, params)
    assert not calls and exhausted.stop
    meter = Meter(path, 0.8)
    with pytest.raises(TimeoutError):
        meter.request(create, client, params)
    assert len(calls) == 1 and meter.stop
    assert Meter(path, 0.8).spent == meter.spent > 0
    assert charge(1_000_000, 200_000, 50_000, 400_000) == 117 * BILLION // 1000
    assert (
        charge(1_000_000, 200_000, 50_000, model="gpt-5.3-codex")
        == 2135 * BILLION // 1000
    )
    with pytest.raises(ValueError):
        charge(2, 3, 1)


def test_meter_settles_once_and_rejects_custom_hosts(tmp_path):
    path = tmp_path / "billing.jsonl"
    meter = Meter(path, 0.8)
    client = Obj(_client=Obj(base_url="https://api.openai.com/v1/"))
    params = dict(model=MODEL, max_output_tokens=800)

    def create(*_, **kw):
        return Obj(
            model=MODEL,
            usage=Obj(
                input_tokens=600,
                input_tokens_details=Obj(cached_tokens=300),
                output_tokens=130,
            ),
            output=[],
        )

    meter.request(create, client, params)
    assert Meter(path, 0.8).spent == charge(600, 300, 130)
    client._client.base_url = "https://other.invalid/v1"
    with pytest.raises(ValueError):
        meter.request(create, client, params)


@pytest.mark.parametrize("suite", ["retrieval", "retrieval-pairs"])
def test_retrieval_benchmark_recomputed_from_rankings(suite):
    data = json.loads((HERE / f"{suite}-results.json").read_text(encoding="utf8"))
    for mode in ("bm25", "dense", "hybrid"):
        rows = [r for r in data["rankings"] if r["mode"] == mode]
        assert len(rows) == len({r["id"] for r in rows}) == data["metrics"]["queries"]
        if suite == "retrieval-pairs":

            def matched(row):
                return any(x.startswith(row["id"] + "-") for x in row["top10"][:3])

            assert (
                sum(
                    matched(a) and matched(b)
                    for a, b in zip(rows[::2], rows[1::2], strict=True)
                )
                == data["metrics"][mode]["both_scenarios_at3"]
            )
        for k in (3, 5):
            hits = sum(
                len({r["id"] + "-i", r["id"] + "-v"} & set(r["top10"][:k]))
                for r in rows
            )
            assert (
                round(hits / (2 * len(rows)), 6) == data["metrics"][mode][f"recall{k}"]
            )


def test_retrieval_groups_compare_identical_queries_in_the_same_area():
    import csv
    from score import pooled_retrieval
    from app.retrieval import CATALOG

    with CATALOG.open(encoding="utf8", newline="") as f:
        areas = {r["id"]: r["area"] for r in csv.DictReader(f, delimiter="|")}
    with (HERE / "retrieval-pairs.psv").open(encoding="utf8", newline="") as f:
        pairs = list(csv.DictReader(f, delimiter="|"))
    assert len(pairs) == len(set(areas.values())) == 30
    assert all(areas[p["first"]] == areas[p["second"]] for p in pairs)
    scores = pooled_retrieval(HERE)
    paired = scores["paired_recall3"]
    assert paired["groups"] == len(pairs)
    for mode in ("bm25", "dense"):
        counts = paired[mode]
        assert counts["more"] + counts["same"] + counts["fewer"] == scores["queries"]
        net = scores["hybrid"]["hits3"] - scores[mode]["hits3"]
        assert counts["delta_pp"] == round(net * 100 / scores["labels"], 3)
        low, high = counts["group_bootstrap_95pct_pp"]
        assert low <= counts["delta_pp"] <= high


def test_reuse_and_judge_results():
    reuse = json.loads((HERE / "reuse-results.json").read_text(encoding="utf8"))
    assert len(reuse["cases"]) == reuse["count_per_group"]
    for group, counts in reuse["summary"].items():
        for name, count in counts.items():
            assert sum(c[group][name] for c in reuse["cases"]) == count
    results = json.loads((HERE / "judge-results.json").read_text(encoding="utf8"))
    accepted = [r for r in results if r["verdict"] == "accepted"]
    assert len({(r["problem"], r["language"]) for r in accepted}) == 12
    assert all(r["passed"] == r["total"] == 13 for r in accepted)
    assert {r["verdict"] for r in results} == {
        "accepted",
        "compile_error",
        "wrong_answer",
        "runtime_error",
        "output_limit",
        "time_limit",
    }


def test_published_traces_can_be_recomputed_offline():
    cases = read(HERE / "branch.jsonl")
    assert len(cases) == 40
    assert [r["case"] for r in cases if "serial" in r["steps"]] == list(range(1, 21))
    e2e = read(HERE / "e2e.jsonl")
    assert len(e2e) == 32
    for row in e2e:
        if row["complete"]:
            assert row["answered"] >= 2 and row["dimensions"] == 6
            assert row["answered"] == row["replays"] == row["references"]
            assert row["status"] == "completed"
        for t in row["raw_tools"]:
            assert not t["target"] or t["in_session"] and t["schema"]
    actual = score(HERE)
    assert actual["decisions"]["exported"] == actual["end_to_end"]["completed"]
    assert actual["decisions"]["questions"] == sum(
        r["answered"] for r in e2e if r["complete"]
    )
    assert actual["decisions"]["handler_matches_sdk"] == actual["decisions"]["exported"]
    assert actual["decisions"]["rated"] == actual["decisions"]["with_support"]
    assert actual["decisions"]["quotes"] == actual["decisions"]["matched_quotes"] > 0
    combined = actual["retrieval"]
    assert combined["queries"] == 120 and combined["labels"] == 240
    assert combined["hybrid"]["hits3"] == 202 and combined["dense"]["hits3"] == 176
    assert actual == json.loads((HERE / "live-results.json").read_text(encoding="utf8"))
    assert actual["total"]["usd"] < 10


def test_budget_does_not_count_as_boundary():
    rows = [
        dict(
            case=21,
            complete=False,
            answered=0,
            replays=0,
            ms=1,
            usage=[],
            actions=[dict(boundary=True, action="finish", closure="budget")],
        ),
        dict(
            case=22,
            complete=False,
            answered=1,
            replays=1,
            ms=1,
            usage=[],
            actions=[dict(boundary=True, action=None, closure=None)],
        ),
    ]
    report = end_to_end(rows)
    assert report["boundary_probes"] == 2
    assert report["boundary_exits"] == 0
    assert report["budget_exits"] == 1 and report["full_length"] == 0


def test_candidate_and_parameter_audit_fail_closed():
    from score import MATERIAL, HISTORY

    read = dict(name=MATERIAL, origin="agent", topic=1, success=True)
    history = dict(name=HISTORY, origin="runtime", topic=1, success=True)
    steps = [
        dict(
            action="switch_topic",
            topic=1,
            candidates=["AG01-i"],
            card="AG01-i",
            tools=[read],
        ),
        dict(action="ask_followup", topic=1, card=None, tools=[history]),
        dict(action="finish", topic=1, closure="budget", tools=[]),
    ]
    record = dict(case=1, version=1, mode="live", steps=steps)
    case = dict(
        case=1,
        complete=True,
        answered=2,
        raw_tools=[{"name": MATERIAL, "target": True}],
    )
    scores = decision_checks([case], [record])
    assert scores["questions"] == 2 and scores["with_card"] == scores["followups"] == 1
    assert scores["covered"] == scores["tool_steps"] == 2
    assert scores["handler_matches_sdk"] == 1
    read["topic"] = 2
    history["success"] = False
    failed = decision_checks([case], [record])
    assert failed["covered"] == failed["handler_matches_sdk"] == 0
    with pytest.raises(ValueError, match="unique completed"):
        decision_checks([case], [record, record])
    steps[1]["card"] = "AG01-v"
    with pytest.raises(ValueError, match="outside"):
        decision_checks([case], [record])


def test_final_report_quote_audit_checks_answer_text_and_topic():
    from decisions import evidence_counts

    ref = {"turn_id": "1", "quote": "用例"}
    report = dict(
        scores=[{"score": 0, "evidence": [ref]}, {"score": None, "evidence": []}],
        topics=[{"topic_id": "B", "score": 2, "evidence": [ref]}],
        strengths=[{"evidence": [dict(ref, quote="未写过")]}],
        weaknesses=[{"evidence": [dict(ref, turn_id="0")]}],
        improvements=[],
    )
    turn = {"id": "1", "answer": "设计用例", "question": {"topic_id": "A"}}
    audit = evidence_counts({"turns": [turn], "report": report})
    assert audit["scored_dimensions"] == 1
    assert audit["rated"] == audit["quotes"] == 4
    assert audit["matched_quotes"] == audit["with_support"] == 1


def test_history_binding_closes_the_required_read_gap_not_every_action():
    from score import historical_coverage

    old = [
        json.loads(s)
        for s in (HERE / "baseline.jsonl").read_text(encoding="utf8").splitlines()
    ]
    runs = read(HERE / "branch.jsonl")
    data = historical_coverage(old, runs)
    assert data["same_opening_topic"] == 20 and data["steps"] == 80
    assert data["original"]["covered"] == 41 and data["original"]["stop"] == 0
    assert data["current"]["covered"] == 80 and data["current"]["stop"] == 20
    assert data["current"]["covered_and_correct"] == 79
    runs[0]["steps"]["more"]["tools"] = []
    runs[0]["steps"]["serial"]["tools"] = []
    assert historical_coverage(old, runs)["current"]["covered"] == 79


def test_five_turn_runner_replays_and_collects_both_reference_batches(
    monkeypatch, tmp_path
):
    from app.engine import Engine
    from live import end_to_end as run_case
    from scenarios import workspace

    rows = workflows()[0]
    batches = []

    def offline(self, wid, mode, stage, context, schema, demo_fn):
        if stage == "analysis":
            return workspace(21, rows)["analysis"]
        if stage == "interview":
            return demo_fn()
        if stage == "turn_review":
            return dict(
                score=3,
                reason="测试引文",
                quote=context["answer"][:8],
                next_practice="复练",
            )
        if stage == "judge":
            result = demo_fn()
            ref = result["improvements"][0]["evidence"]
            for item in result["scores"]:
                item.update(score=3, evidence=ref)
            return result
        assert stage == "reference_answers"
        batches.append(len(context["turns"]))
        return {
            "answers": [
                dict(
                    turn_id=t["turn_id"],
                    answer=t["answer"],
                    key_points=["仅用于流程测试"],
                )
                for t in context["turns"]
            ]
        }

    monkeypatch.setattr(Engine, "call", offline)
    result = run_case(21, rows, Obj(samples=[], raw_calls=[]), tmp_path)
    assert result["complete"], result
    assert result["replays"] == result["references"] == 5 and batches == [4, 1]
    assert (
        result["actions"][1]["boundary"]
        and result["actions"][-1]["closure"] == "budget"
    )
    assert not result["usage"]
    from decisions import snapshot
    import sqlite3

    conn = sqlite3.connect(tmp_path / "e2e.sqlite3")
    try:
        result["encoder"] = conn.execute(
            "SELECT json_extract(data, '$.sessions[0].plan.encoder') FROM workspaces WHERE json_extract(data, '$.name')='模拟面试 21'"
        ).fetchone()[0]
        trace = snapshot(conn, result, rows)
        assert len(trace["steps"]) == 6 and trace["case"] == 21
        wrong = [{**rows[0], "resume": "另一份材料"}] + rows[1:]
        with pytest.raises(ValueError, match="matching"):
            snapshot(conn, result, wrong)
    finally:
        conn.close()
