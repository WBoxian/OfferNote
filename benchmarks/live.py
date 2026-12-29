"""Metered evaluation on synthetic records only. No default API calls."""

import argparse
from contextlib import redirect_stdout
from copy import deepcopy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import time

from meter import Meter, BASE_URL, BILLION, MODEL, FOLDER, RUN_FOLDER
from scenarios import (
    answers,
    materials,
    profiles,
    scripted_answer,
    workflows,
    workspace,
)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))


class Events:
    def __init__(self):
        self.events = []

    def event(self, wid, event):
        self.events.append(event)


def branch(number, rows, meter):
    from app.engine import Engine, ModelError
    from app.interview import new_session, answer_turn
    from app.schemas import SessionInput, AnswerInput

    if number > 20:
        rows = rows[::-1]
    source = workspace(number, rows)
    engine = Engine(Events())
    entry = {"case": number, "steps": {}}

    def measure(name, previous=None, answer=None):
        s = deepcopy(previous)
        engine.parallel = name != "serial"
        start = len(meter.samples)
        engine.store.events.clear()
        before = time.perf_counter()
        step = {}
        entry["steps"][name] = step
        try:
            if previous is None:
                s = new_session(
                    engine,
                    source,
                    SessionInput(mode="live", count=8, max_topic_turns=5),
                    [],
                )
            else:
                body = AnswerInput(
                    answer=answer,
                    question_id=s["questions"][-1]["id"],
                    request_id=f"fixture-{number}-{name}",
                )
                if name in ("stop", "more"):
                    ctrl = deepcopy(s)
                    ctrl["mode"] = "demo"
                    answer_turn(Engine(Events()), ctrl, body)
                    step["baseline"] = ctrl["trace"][-1]["action"]
                    before = time.perf_counter()
                answer_turn(engine, s, body)
            trace = s["trace"][-1]
            step["action"] = trace["action"]
            step["closure"] = trace["closure"]
            step["card"] = trace.get("card_id")
            if s["turns"]:
                a = s["assessments"][s["turns"][-1]["id"]]
                step.update(
                    review=a["status"],
                    decision_ms=trace["decision_ms"],
                    review_ms=trace["review_ms"],
                )
        except ModelError as e:
            step["error"] = str(e)[:150]
        step["ms"] = round((time.perf_counter() - before) * 1000)
        step["usage"] = meter.samples[start:]
        labels = {t["id"]: x for t, x in zip(s["topics"], "AB")} if s else {}
        step["current"] = labels.get(previous["current_topic_id"]) if previous else None
        step["target"] = labels.get(s["current_topic_id"]) if s else None
        step["tools"] = [
            {
                "origin": e.get("origin", "agent"),
                "name": e["name"],
                "topic": labels.get(e["topic_id"]),
                "success": e["status"] == "success",
            }
            for e in engine.store.events
            if e["stage"] == "tool"
        ]
        return None if "error" in step else s

    initial = measure("open")
    if not initial or meter.stop:
        return entry
    row = next(row for row in rows if row["topic"] == initial["questions"][0]["topic"])
    if number <= 20 and number % 2 == 0:
        measure("serial", initial, row["first"])
    if meter.stop:
        return entry
    follow = measure("follow", initial, row["first"])
    if number <= 20 and number % 2 and not meter.stop:
        measure("serial", initial, row["first"])
    if not follow or follow["trace"][-1]["action"] != "ask_followup":
        return entry
    stimuli = answers(number, row)
    for name in ["stop", "more"] if number % 2 else ["more", "stop"]:
        if meter.stop:
            break
        measure(name, follow, stimuli[name])
    return entry


def tool_audit(calls, session):
    topics = {t["id"] for t in session.get("topics", [])}
    results = []
    trace = session.get("trace", [])
    for name, text in calls:
        try:
            args = json.loads(text)
        except (ValueError, TypeError):
            args = None
        rubric = name == "read_scoring_rubric" and args == {}
        topic = args.get("topic_id") if isinstance(args, dict) else None
        schema_ok = rubric or (
            name == "read_material_evidence"
            and isinstance(topic, str)
            and args == {"topic_id": topic}
        )
        in_scope = bool(schema_ok and (rubric or topic in topics))
        results.append(
            {
                "name": name
                if name in ("read_material_evidence", "read_scoring_rubric")
                else "unknown",
                "schema": schema_ok,
                "in_session": in_scope,
                "target": bool(
                    in_scope and trace and (rubric or topic == trace[-1]["topic_id"])
                ),
            }
        )
    return results


def end_to_end(number, rows, meter, folder):
    from fastapi.testclient import TestClient
    from app.main import create_app

    entry = {
        "case": number,
        "answered": 0,
        "complete": False,
        "raw_tools": [],
        "replays": 0,
    }
    budget = 5 if len(rows) == 3 else 3
    w = None
    start = len(meter.samples)
    t = time.perf_counter()
    try:
        app = create_app(str(folder / "e2e.sqlite3"))
        with TestClient(app) as client:

            def request(method, path, payload=None):
                before = len(meter.raw_calls)
                r = client.request(method, "/api/workspaces" + path, json=payload)
                if len(meter.raw_calls) > before:
                    session = r.json()["sessions"][-1] if r.is_success else {}
                    entry["raw_tools"].extend(
                        tool_audit(meter.raw_calls[before:], session)
                    )
                if not r.is_success:
                    raise ValueError(f"{r.status_code} {path.split('/')[-1]}")
                return r.json()

            w = request(
                "POST", "", {"name": f"模拟面试 {number}", "role": rows[0]["role"]}
            )
            base = "/" + w["id"]
            request("PUT", base + "/materials", materials(rows))
            request("POST", base + "/analyze", {"mode": "live"})
            item = request(
                "POST",
                base + "/sessions",
                {"mode": "live", "count": budget, "max_topic_turns": 3},
            )
            s = item["sessions"][-1]
            for i in range(budget):
                if s["status"] != "active":
                    break
                q = s["questions"][-1]
                text = scripted_answer(number, rows, i, q)
                if budget == 5:
                    # Preserve failed decisions in the denominator, including the boundary probe.
                    entry.setdefault("actions", []).append(
                        {"boundary": i == 1, "action": None, "closure": None}
                    )
                path = base + f"/sessions/{s['id']}/answers"
                payload = {
                    "answer": text,
                    "question_id": q["id"],
                    "request_id": f"e2e-{number:03}-{i}",
                    "expected_revision": item["revision"],
                }
                item = request("POST", path, payload)
                s = item["sessions"][-1]
                if budget == 5:
                    decision = s["trace"][-1]
                    entry["actions"][-1].update(
                        action=decision["action"], closure=decision["closure"]
                    )
                entry["answered"] = len(s["turns"])
                calls = len(meter.samples)
                again = request("POST", path, payload)["sessions"][-1]
                if len(meter.samples) != calls or again["turns"] != s["turns"]:
                    raise ValueError("replayed answer executed twice")
                entry["replays"] += 1
            s = request("GET", base)["sessions"][-1]
            report = s.get("report") or {}
            refs = report.get("reference_answers") or []
            entry.update(
                status=s["status"],
                references=len(refs),
                dimensions=len(report.get("scores", [])),
                assessments=sum(
                    a["status"] == "verified" for a in s.get("assessments", {}).values()
                ),
                warnings=len(report.get("warnings", [])),
                verified_weight=report.get("covered_weight", 0),
                complete=s["status"] == "completed"
                and report.get("total_score") is not None
                and len(refs) == len(s["turns"])
                and {ref["turn_id"] for ref in refs}
                == {turn["id"] for turn in s["turns"]}
                and len(report.get("scores", [])) == 6
                and len(s["turns"]) >= 2,
            )
    except ValueError as err:
        entry["error"] = str(err)[:50]
    if w:
        events = app.state.store.events(w["id"])
        entry["stages"] = [
            {
                k: event.get(k)
                for k in (
                    "stage",
                    "status",
                    "model_requests",
                    "tokens",
                    "repairs",
                    "duration_ms",
                    "origin",
                )
            }
            for event in reversed(events)
        ]
    entry.update(
        ms=round((time.perf_counter() - t) * 1000), usage=meter.samples[start:]
    )
    return entry


def main():
    arg = argparse.ArgumentParser()
    arg.add_argument("suite", choices=["branch", "e2e"])
    arg.add_argument("--live", action="store_true", required=True)
    arg.add_argument("--limit-usd", type=float, required=True)
    arg.add_argument("--count", type=int)
    arg.add_argument(
        "--expected-version",
        required=True,
        help="Abort before billing if the interview protocol changed",
    )
    arg.add_argument(
        "--next-after-timeout",
        action="store_true",
        help="Keep the failed case and its reservation. Stop after two consecutive network failures.",
    )
    opt = arg.parse_args()
    if opt.expected_version != RUN_FOLDER.name:
        arg.error(
            f"Expected protocol {opt.expected_version}, installed {RUN_FOLDER.name}"
        )
    if not 0 < opt.limit_usd <= 10:
        arg.error("Expected 0 < USD <= 10")
    if not os.getenv("OPENAI_API_KEY"):
        arg.error("Set OPENAI_API_KEY")
    folder = RUN_FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    os.environ.update(
        OFFERNOTE_MODEL=MODEL,
        OFFERNOTE_BASE_URL=BASE_URL,
        OFFERNOTE_API_KEY=os.environ["OPENAI_API_KEY"],
        OFFERNOTE_MAX_TOKENS="4800" if opt.suite == "e2e" else "2048",
        OFFERNOTE_DB=str(folder / "isolated.sqlite3"),
        OFFERNOTE_REDIS_URL="",
    )
    from app.agent_loop import GRAPH  # noqa: F401
    from app.retrieval import bank

    encoder = bank().encoder.name
    if not encoder.startswith("bge"):
        arg.error("Install BGE before evaluation")
    meter = Meter(FOLDER / "billing.jsonl", opt.limit_usd)
    meter.install()
    dest = folder / (opt.suite + ".jsonl")
    seen = (
        {
            json.loads(line)["case"]
            for line in dest.read_text(encoding="utf8").splitlines()
        }
        if dest.exists()
        else set()
    )
    pairs = profiles()
    if opt.suite == "e2e":
        pairs.extend(workflows())
    maximum = 40 if opt.suite == "branch" else len(pairs)
    if opt.suite == "e2e":
        for pair in pairs:
            materials(pair)
    consecutive = 0
    for n in range(1, min(maximum, opt.count or maximum) + 1):
        if n in seen:
            continue
        started = datetime.now(timezone.utc).isoformat(timespec="seconds")
        meter.scope = f"{folder.name}/{opt.suite}-{n}"
        with open(os.devnull, "w") as mute, redirect_stdout(mute):
            if opt.suite == "branch":
                data = branch(n, pairs[(n - 1) % 20], meter)
            else:
                data = end_to_end(n, pairs[n - 1], meter, folder)
        data.update(
            model=MODEL, prompt_version=folder.name, encoder=encoder, utc=started
        )
        with dest.open("a", encoding="utf8", newline="\n") as f:
            f.write(json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n")
        print(
            opt.suite,
            n,
            "USD incl. holds",
            round(meter.spent / BILLION, 4),
            data.get(
                "complete",
                {
                    k: s.get("action", s.get("error"))
                    for k, s in data.get("steps", {}).items()
                },
            ),
            flush=True,
        )
        consecutive = consecutive + 1 if meter.network_failure else 0
        if (
            meter.stop
            and opt.next_after_timeout
            and meter.network_failure
            and consecutive == 1
            and not meter.hard_stop
        ):
            meter.stop = meter.network_failure = False
        if meter.stop:
            raise SystemExit(
                "Stopped on budget or transport error. Check local ledger."
            )


if __name__ == "__main__":
    from filelock import FileLock, Timeout

    lock_path = FOLDER / "billing.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with FileLock(lock_path, timeout=0):
            main()
    except Timeout:
        raise SystemExit("Another live benchmark owns the shared budget.") from None
