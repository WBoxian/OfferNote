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
