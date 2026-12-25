"""Controlled replay of explicitly approved follow-ups. No API calls or production telemetry."""

import csv
import json
from copy import deepcopy
from pathlib import Path
import sys

from scenarios import profiles, workspace, answers

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.engine import Engine  # noqa: E402
from app.interview import answer_turn, new_session  # noqa: E402
from app.memory import candidate  # noqa: E402
from app.retrieval import bank  # noqa: E402
from app.schemas import AnswerInput, SessionInput  # noqa: E402


class Discard:
    def event(self, *_):
        pass


def respond(engine, s, text):
    answer_turn(
        engine,
        s,
        AnswerInput(
            question_id=s["questions"][-1]["id"],
            request_id="replay-" + str(len(s["turns"])),
            answer=text,
        ),
    )


def replay(idx, row, other, example):
    """Hold the material, current topic, depth and opening question constant."""
    engine = Engine(Discard())
    source = workspace(idx, (row, other))
    old = new_session(engine, source, SessionInput(mode="demo", count=2), [])
    respond(engine, old, row["first"])
    # Synthetic history: this question is explicitly accepted and answered.
    saved = old["questions"][-1]
    saved.update(text=example["followup"], intent="验证" + row["topic"] + "的实际做法")
    respond(engine, old, row["more"])
    old.update(status="completed", feedback={saved["id"]: "keep"})
    source["sessions"] = [old]
    template = new_session(engine, source, SessionInput(mode="demo", count=4), [])
    template["questions"][0].update(text=old["questions"][0]["text"])
    trials = {
        "paraphrase": example["paraphrase"],
        "changed_topic": other["first"],
        "boundary": row["first"] + answers(idx, row)["stop"],
        "dismissed": row["first"],
    }
    results = {}
    for label, text in trials.items():
        current = deepcopy(template)
        if label == "dismissed":
            veto = deepcopy(old)
            veto["feedback"][saved["id"]] = "dismiss"
            current = new_session(
                engine,
                {**source, "sessions": [veto]},
                SessionInput(mode="demo", count=4),
                [],
            )
            current["questions"][0].update(text=old["questions"][0]["text"])
        control = deepcopy(current)
        control["turns"].append({"question": current["questions"][-1], "answer": text})
        _, exact = candidate(control, semantic=False)
        respond(engine, current, text)
        last = current["trace"][-1]
        adopted = last.get("reused") == saved["id"]
        if adopted:
            assert current["questions"][-1]["text"] == saved["text"]
            assert current["questions"][-1]["origin_id"] == saved["id"]
        results[label] = {
            "reused": adopted,
            "lexical": bool(exact),
            "shown": bool(last.get("exposed")),
        }
    return results


def main():
    with Path(__file__).with_suffix(".psv").open(encoding="utf8") as f:
        examples = {item["topic"]: item for item in csv.DictReader(f, delimiter="|")}
    rows = [pair for a, b in profiles() for pair in ((a, b), (b, a))]
    assert len(rows) == len(examples) == 40
    if not bank().encoder.name.startswith("bge"):
        raise SystemExit("Install the local BGE model before replay.")
    runs = [
        replay(i, row, other, examples[row["topic"]])
        for i, (row, other) in enumerate(rows, 1)
    ]
    summary = {
        name: {key: sum(r[name][key] for r in runs) for key in r0}
        for name, r0 in runs[0].items()
    }
    data = {
        "encoder": bank().encoder.name,
        "count_per_group": len(rows),
        "summary": summary,
        "cases": runs,
    }
    print(json.dumps(summary))
    Path(__file__).with_name("reuse-results.json").write_text(
        json.dumps(data, separators=(",", ":")) + "\n", encoding="utf8"
    )


if __name__ == "__main__":
    main()
