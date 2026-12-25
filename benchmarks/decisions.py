"""Export sanitized decision traces for a completed synthetic run, without API calls."""

from contextlib import closing
import json
from pathlib import Path
import sqlite3

from scenarios import materials, profiles, workflows
from score import read

FOLDER = Path(__file__).resolve().parents[1] / "data" / "eval"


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
    candidates = conn.execute(
        """SELECT data FROM workspaces
        WHERE json_extract(data, '$.name') = ?""",
        (f"模拟面试 {n}",),
    )
    inputs = materials(fixture)
    matching = []
    for (raw,) in candidates:
        item = json.loads(raw)
        if item["role"] != fixture[0]["role"] or any(
            item.get(field) != value for field, value in inputs.items()
        ):
            continue
        for session in item["sessions"]:
            if (
                session["mode"] == "live"
                and session["status"] == "completed"
                and all(session["snapshot"].get(k) == v for k, v in inputs.items())
                and session["plan"]["encoder"] == row["encoder"]
                and [turn["request_id"] for turn in session["turns"]]
                == [f"e2e-{n:03}-{i}" for i in range(row["answered"])]
            ):
                matching.append(session)
    if len(matching) != 1:
        raise ValueError(
            f"Expected exactly one matching synthetic interview for case {n}"
        )
    return {
        "case": n,
        "evidence": evidence_counts(matching[0]),
        **decision_trace(matching[0]),
    }


def export(folder):
    runs = read(folder / "e2e.jsonl")
    fixtures = profiles() + workflows()
    url = (folder / "e2e.sqlite3").resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(url, uri=True)) as conn:
        records = [
            snapshot(conn, row, fixtures[row["case"] - 1])
            for row in runs
            if row["complete"]
        ]
    (folder / "decisions.jsonl").write_text(
        "".join(json.dumps(r, separators=(",", ":")) + "\n" for r in records),
        encoding="utf8",
        newline="\n",
    )
    print(f"Exported traces from {len(records)} of {len(runs)} test sessions.")


if __name__ == "__main__":
    export(FOLDER)
