"""Cross-check recorded requests with committed steps, including unfinished sessions."""

from collections import Counter, defaultdict
import json
from math import ceil


def timings(values):
    if not values:
        return {"n": 0}
    v = sorted(values)
    n = len(v)
    return {
        "n": n,
        "mean_ms": round(sum(v) / n, 2),
        "p50_ms": v[ceil(n / 2) - 1],
        "p95_ms": v[ceil(n * 0.95) - 1],
    }


def failures(row):
    if row["complete"]:
        return None
    if row.get("error"):
        return row["error"]
    if row.get("status") != "completed":
        return "unfinished_report"
    if row.get("references") != row["answered"]:
        return "missing_references"
    return "incomplete_report"


def check_raw(row, trace):
    """Align only persisted calls to their actual tool target, in request order."""
    tools = [
        (t, step["topic"])
        for step in trace
        for t in step["tools"]
        if t["origin"] == "agent"
    ]
    raw = row["raw_tools"]
    if len(raw) < len(tools) or (not row.get("error") and len(raw) != len(tools)):
        raise ValueError("Unexpected number of raw and committed calls")
    for original, (event, target) in zip(raw, tools):
        right = original["in_session"] and (
            original["name"] == "read_scoring_rubric" or event["topic"] == target
        )
        if (
            original["name"] != event["name"]
            or right != original["target"]
            or (event["success"] and not original["schema"])
        ):
            raise ValueError("SDK records do not match the committed tool trace")
    tail = raw[len(tools) :]
    if any(t["target"] for t in tail):
        raise ValueError("An uncommitted decision cannot validate its target")
    return Counter(
        committed=len(tools),
        on_target=sum(t["target"] for t in raw),
        unverified=len(tail),
        off_target=sum(not t["target"] for t in raw[: len(tools)]),
        unverified_material=sum(t["name"] == "read_material_evidence" for t in tail),
    )


def audit(runs, traces, partial):
    all_traces = traces + partial
    index = {t["case"]: t for t in all_traces}
    complete = {r["case"] for r in runs if r["complete"]}
    expected = {
        r["case"]
        for r in runs
        if "status" in r or r.get("error", "").endswith(" answers")
    }
    if (
        len(index) != len(all_traces)
        or set(index) != expected
        or {t["case"] for t in traces} != complete
    ):
        raise ValueError("Expected exactly one trace for each saved interview")
    problems, tools = defaultdict(list), Counter()
    latency = defaultdict(list)
    errors = Counter()
    for row in runs:
        if reason := failures(row):
            problems[reason].append(row["case"])
        for s in row["stages"]:
            if s["stage"] != "tool":
                latency[s["stage"]].append(s["duration_ms"])
                if s["status"] != "success":
                    errors[s["stage"]] += 1
        steps = index.get(row["case"], {}).get("steps", [])
        if len(steps) != (row["answered"] + 1 if row["case"] in index else 0):
            raise ValueError("Unexpected length of committed trace")
        tools.update(check_raw(row, steps))
        for s in steps[1:]:
            if s["closure"] not in ("budget", "user_finish"):
                latency["committed_decision_and_review"].append(s["duration_ms"])
    return {
        "failures": dict(problems),
        "stage_errors": dict(errors),
        "tool_targets": dict(tools),
        "timings": {k: timings(v) for k, v in sorted(latency.items())},
    }


def load_rows(path):
    return [json.loads(line) for line in path.read_text(encoding="utf8").splitlines()]
