"""Failure replays must be paired, bounded, and restricted to the synthetic fixtures."""

import json
from pathlib import Path
import sqlite3
import sys
from types import SimpleNamespace

import pytest

BENCH = Path(__file__).resolve().parents[2] / "benchmarks"
sys.path.insert(0, str(BENCH))
from recovery import ARMS, failures, measure, phase_for, probe  # noqa: E402
from meter import MODEL  # noqa: E402
from scenarios import materials, workflows  # noqa: E402
from trace_audit import audit  # noqa: E402


def failed_decision():
    return {
        "case": 21,
        "model": MODEL,
        "prompt_version": ARMS[0],
        "encoder": "synthetic",
        "answered": 0,
        "complete": False,
        "error": "502 answers",
        "stages": [],
    }


def test_recorded_rounds_and_unverifiable_arguments_are_separate():
    row = failed_decision()
    raw = dict(name="read_material_evidence", schema=True, target=True, in_session=True)
    row["raw_tools"] = [raw, dict(raw, target=False, in_session=False)]
    tool = dict(name=raw["name"], origin="agent", success=True, topic=1)
    partial = [{"case": 21, "steps": [{"topic": 1, "tools": [tool]}]}]
    out = audit([row], [], partial)
    assert out["failures"] == {"502 answers": [21]}
    assert out["tool_targets"] == dict(
        committed=1, on_target=1, off_target=0, unverified=1, unverified_material=1
    )
    tool["topic"] = 2
    with pytest.raises(ValueError, match="SDK"):
        audit([row], [], partial)
    with pytest.raises(ValueError, match="one trace"):
        audit([row], partial, partial)


def test_replay_pairs_select_only_failed_answer_submissions():
    rows = [
        failed_decision(),
        {"complete": True},
        {"complete": False, "error": "502 analyze"},
    ]
    assert failures(rows) == rows[:1]
    assert [phase_for(i, ARMS[0]) for i in range(4)] == [1, 2, 1, 2]
    assert [phase_for(i, ARMS[1]) for i in range(4)] == [2, 1, 2, 1]


def test_copy_for_both_protocols_has_identical_input_and_rejects_mixed_material():
    fixture = workflows()[0]
    row = failed_decision()
    case = {
        "role": fixture[0]["role"],
        "name": "模拟面试 21",
        **materials(fixture),
        "sessions": [
            {
                "status": "active",
                "memory": [],
                "demonstration": False,
                "mode": "live",
                "prompt_version": ARMS[0],
                "plan": {"encoder": row["encoder"]},
                "turns": [],
                "created_at": "unchanged",
                "budget": {"total_turns": 5},
                "questions": [{"text": "项目", "topic": "验证", "follow_up_depth": 0}],
                "snapshot": materials(fixture),
            }
        ],
    }
    with sqlite3.connect(":memory:") as conn:
        conn.execute("CREATE TABLE workspaces(data)")
        conn.execute("INSERT INTO workspaces VALUES (?)", (json.dumps(case),))
        a, b = [probe(conn, row, fixture) for _ in ARMS]
        assert a == b and len(a[0]["turns"]) == 1
        assert not json.loads(
            conn.execute("SELECT data FROM workspaces").fetchone()[0]
        )["sessions"][0]["turns"]
        with pytest.raises(ValueError, match="matching"):
            probe(conn, row, [{**fixture[0], "resume": "altered"}, *fixture[1:]])


@pytest.mark.parametrize("accepted", [True, False])
def test_replay_samples_one_decision_without_grading_or_writing(monkeypatch, accepted):
    from app import interview
    from app.engine import ModelError

    def sample(engine, session):
        engine.store.event(
            "test",
            {
                "stage": "interview",
                "repairs": 1,
                "model_requests": 2,
                "validation_errors": [{"type": "invalid_target"}],
            },
        )
        if not accepted:
            raise ModelError("unpublished prompt")
        session["trace"].append({"action": "ask_followup"})

    monkeypatch.setattr(interview, "decide", sample)
    measured = measure({"trace": []}, SimpleNamespace(samples=[]))
    assert measured["accepted"] is accepted
    assert measured["repair"] == 1 and measured["model_requests"] == 2
    assert measured["rejection_codes"] == ["invalid_target"]
    assert "unpublished" not in str(measured)


def test_paired_recovery_never_credits_singles_or_cross_material():
    from study import paired

    runs = [failed_decision(), dict(failed_decision(), case=24)]

    def trial(case, arm, passed):
        return dict(
            model=MODEL,
            case=case,
            prompt_version=ARMS[arm],
            input_sha256="f" * 64,
            phase=phase_for(0 if case == 21 else 1, ARMS[arm]),
            accepted=passed,
            action="switch_topic" if passed else None,
            model_requests=1,
            repair=0,
            ms=5,
            usage=[[100, 20, 10, 5]],
            rejection_codes=[],
        )

    records = [trial(21, 0, False), trial(21, 1, True), trial(24, 0, True)]
    result = paired(runs, records)
    assert result["outcome"]["only_new"] == 1
    assert result["outcome"]["unpaired"] == 1
    assert result["paired"][ARMS[0]]["accepted"] == 0
    with pytest.raises(ValueError, match="duplicate"):
        paired(runs, records + records[:1])
    records[1]["input_sha256"] = "9" * 64
    with pytest.raises(ValueError, match="differ"):
        paired(runs, records)


def test_published_budget_counts_only_unresolved_holds_and_refuses_bad_settlements():
    from study import ledger, cost, charge, verify_settled

    scope = ARMS[0] + "/e2e"
    hold = dict(state="hold", cost=50000, id="a", scope=scope + "-1")
    usage = [100, 20, 10, 5]
    final = dict(hold, state="settled", usage=usage, cost=charge(*usage))
    group = ledger([hold, final, dict(hold, id="b")])[scope]
    assert group["pending"] == group["settled"] == 1
    assert cost(group) == final["cost"] + hold["cost"]
    verify_settled([usage], group)
    with pytest.raises(ValueError, match="reconcile"):
        verify_settled([usage, usage], group)
    with pytest.raises(ValueError, match="Settlement"):
        ledger([hold, dict(final, cost=1)])


def test_comparison_uses_only_shared_prefixes_and_keeps_rejected_actions():
    from study import matched_paths

    start = dict(action="switch_topic", current=None, target="A")
    follow = dict(action="ask_followup", current="A", target="A")
    advance = dict(
        action="switch_topic",
        current="A",
        target="B",
        closure="knowledge_boundary",
        baseline="ask_followup",
    )
    detail = dict(follow, baseline="ask_followup")
    steps = dict(open=start, follow=follow, stop=advance, more=detail)
    rows = [
        {"steps": steps},
        {"steps": dict(steps, more=dict(detail, error="rejected"))},
        {"steps": {"open": start, "follow": follow, "more": detail}},
        {"steps": dict(steps, follow=start)},
        {"steps": {}},
    ]
    counts = matched_paths(rows)
    assert counts["planned"] == 10 and counts["matched"] == counts["excluded"] == 5
    assert counts["agent_hits"] == 4 and counts["fixed_hits"] == 3
    assert counts["delta_pp"] == 20
    assert counts["by_response"]["stop"]["agent_only"] == 2
    assert counts["by_response"]["more"]["fixed_only"] == 1
    assert matched_paths([rows[-1]])["agent_pct"] is None
