"""Recompute offline scores using saved rankings and independent synthetic labels."""

from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path
import sys

import pytest

HERE = Path(__file__).resolve().parents[2] / "benchmarks"
sys.path.insert(0, str(HERE))
import compression  # noqa: E402
import contention  # noqa: E402
import formats  # noqa: E402
import passages  # noqa: E402
import scope  # noqa: E402


def read(file):
    return json.loads((HERE / file).read_text(encoding="utf8"))


def test_passage_holdout_matches_frozen_development_protocol():
    docs, dev, test = passages.corpus()
    assert not {q.doc for q in dev} & {q.doc for q in test}
    lock = read(passages.LOCK)
    results = read(passages.TEST)
    assert lock["questions"] == len(dev) and results["questions"] == len(test)
    assert len(docs) == results["documents"] == lock["documents"]
    assert results["encoder"] == lock["encoder"]
    assert (
        sha256(passages.RECORDS.read_bytes()).hexdigest()
        == lock["record_sha256"]
        == results["record_sha256"]
    )
    assert sha256(passages.LOCK.read_bytes()).hexdigest() == results["tuning_sha256"]
    assert [r["layout"] for r in lock["grid"]] == [asdict(x) for x in passages.grid()]
    assert (
        max(lock["grid"], key=passages.quality)["layout"]
        == lock["chosen"]
        == asdict(passages.Layout())
    )
    assert [r["method"] for r in results["runs"]] == [
        "flat",
        "expanded",
        "bm25",
        "dense",
        "hybrid",
    ]
    for run in results["runs"]:
        method = run["method"]
        layout = passages.Layout(**run["layout"])
        assert layout == (
            passages.Layout() if passages.structure(method) else passages.BASELINE
        )
        recomputed = passages.metrics(docs, test, run["top3"], layout, method)
        assert recomputed == {key: run[key] for key in recomputed}
    report = read(scope.OUTPUT)
    assert scope.summarize(docs, test, results, report.pop("top3")) == report


def test_passage_needs_both_exact_spans_from_the_right_source():
    q = passages.corpus()[2][0]
    texts = {
        ("other", 0): "".join(q.required),
        (q.doc, 0): q.required[0],
        (q.doc, 1): q.required[1],
    }
    assert passages.rank_for(q, [("other", 0), (q.doc, 0)], texts) == 0
    assert passages.rank_for(q, list(texts), texts) == 3
    with pytest.raises(ValueError, match="Invalid top K"):
        passages.metrics(
            {q.doc: "text"}, [q], [[[q.doc, 0]] * 2], passages.Layout(), "hybrid"
        )


def test_long_history_replay_is_reproducible():
    result = compression.evaluate()
    assert result == read("compression-results.json")
    methods = result["methods"]
    auto = methods["automatic"]
    assert auto["chars"] == methods["clause_24"]["chars"] < methods["last4"]["chars"]
    assert auto["targeted_reads"] == auto["exact_readbacks"] == 100 - auto["detail"] > 0
    assert all(
        methods["user_marked"][k] == 100 for k in methods["full"] if k != "chars"
    )


def test_answer_commit_race_between_two_app_instances(tmp_path):
    result = contention.run(tmp_path / "shared.sqlite3", waves=1, pairs=2)
    assert result["requests"] == 4
    assert result["races"]["two_edits"]["conflicts"] == 1
    for row in result["races"].values():
        assert row["single_execution"] == row["idempotent_retries"] == 1
        assert row["conflicts"] + row["replay_responses"] == 1


def test_real_file_pipeline_counts_exact_and_newline_relaxed_results_separately():
    docs, _, held_out = passages.corpus()
    report = read("format-results.json")
    assert (
        report["files_per_format"] == len(docs) == 8 * report["workspaces_per_format"]
    )
    assert set(report["formats"]) == {
        "md",
        "docx",
        "a4_raw",
        "a4_reflow",
        "narrow_raw",
        "narrow_reflow",
    }
    for entry in report["formats"].values():
        assert formats.describe(held_out, entry["observations"]) == {
            "by_field": entry["by_field"],
            "totals": entry["totals"],
        }
    q = held_out[0]
    name = "fixture.pdf"
    source = {"name": name, "text": "\n".join(q.required[0]) + q.required[1]}
    assert formats.observe(q, name, [source], [source]) == [False, None, 0, True]
    assert formats.observe(q, "other.pdf", [], [source]) == [False, None, 0, False]
