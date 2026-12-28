"""Export sanitized decision traces for a completed synthetic run, without API calls."""

from contextlib import closing
import argparse
import json
import sqlite3

from scenarios import profiles, workflows
from snapshots import load_session
from score import read
from meter import FOLDER, RUN_FOLDER


def evidence_counts(session):
    """Re-read final ratings against stored answers. Never export text or source IDs."""
    turns = {turn["id"]: turn for turn in session["turns"]}
    report = session["report"]
    result = {
        "scored_dimensions": 0,
        "scored_topics": 0,
        "topics": len(report["topics"]),
        "rated": 0,
        "with_support": 0,
        "quotes": 0,
        "matched_quotes": 0,
    }
    for key in ("scores", "topics", "strengths", "weaknesses", "improvements"):
        for item in report[key]:
            if item.get("score", 1) is None:
                continue
            if key == "scores":
                result["scored_dimensions"] += 1
            elif key == "topics":
                result["scored_topics"] += 1
            result["rated"] += 1
            matches = []
            for ref in item["evidence"]:
                turn = turns.get(ref["turn_id"])
                quote = ref["quote"]
                matches.append(
                    bool(
                        turn
                        and quote.strip()
                        and quote in turn["answer"]
                        and (
                            not item.get("topic_id")
                            or item["topic_id"] == turn["question"]["topic_id"]
                        )
                    )
                )
            result["quotes"] += len(matches)
            result["matched_quotes"] += sum(matches)
            result["with_support"] += int(bool(matches) and all(matches))
    return result


def snapshot(conn, row, fixture):
    from app.export import decision_trace

    n = row["case"]
    session = load_session(conn, row, fixture, row.get("status", "active"))
    result = {"case": n, **decision_trace(session)}
    if row["complete"]:
        result["evidence"] = evidence_counts(session)
    return result


def export(folder):
    runs = read(folder / "e2e.jsonl")
    fixtures = profiles() + workflows()
    url = (folder / "e2e.sqlite3").resolve().as_uri() + "?mode=ro"
    if {r["prompt_version"] for r in runs} != {folder.name}:
        raise ValueError("Select a complete, single-protocol source folder")
    with closing(sqlite3.connect(url, uri=True)) as conn:
        records = [
            snapshot(conn, row, fixtures[row["case"] - 1])
            for row in runs
            if row["complete"]
        ]
        partial = [
            snapshot(conn, row, fixtures[row["case"] - 1])
            for row in runs
            if not row["complete"]
            and ("status" in row or row.get("error", "").endswith(" answers"))
        ]
    for name, rows in (("decisions", records), ("partial", partial)):
        (folder / f"{name}.jsonl").write_text(
            "".join(json.dumps(r, separators=(",", ":")) + "\n" for r in rows),
            encoding="utf8",
            newline="\n",
        )
        print(f"Exported {name} from {len(rows)} of {len(runs)} test sessions.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--version",
        choices=("interview-v3.2", RUN_FOLDER.name),
        default=RUN_FOLDER.name,
    )
    export(FOLDER / parser.parse_args().version)
