"""Recompute from the published, pseudonym-free trace rows. No network or third-party packages."""

import argparse
from collections import Counter
import csv
import json
from math import ceil
from pathlib import Path
import random
from statistics import mean

from meter import BILLION, MODEL, charge
from trace_audit import audit, load_rows
from app.pricing import LEGACY_MODEL

HERE = Path(__file__).resolve().parent
STEPS = ("open", "follow", "stop", "more")
MATERIAL = "read_material_evidence"
HISTORY = "read_topic_history"
RUBRIC = "read_scoring_rubric"


def read(path):
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    if [r["case"] for r in rows] != list(range(1, len(rows) + 1)):
        raise ValueError("Cases must have consecutive unique IDs")
    if len({r["model"] for r in rows}) > 1 or not all(
        r["model"] in (MODEL, LEGACY_MODEL) and r["encoder"] == "bge-small-zh-v1.5-int8"
        for r in rows
    ):
        raise ValueError("Mixed models")
    return rows


def pct(n, d):
    return round(n * 100 / d, 3) if d else None


def summary(stages, model):
    if not stages:
        return {"count": 0}
    times = sorted(s["ms"] for s in stages)
    usages = [v for s in stages for v in s["usage"]]
    n = len(times)
    if any(len(v) != (4 if model == MODEL else 3) for v in usages):
        raise ValueError("Token counters do not match model")
    cost = sum(charge(*v, model=model) for v in usages) / BILLION
    inputs = sum(t[0] for t in usages)
    cached = sum(t[1] for t in usages)
    outputs = sum(t[2] for t in usages)
    return dict(
        count=n,
        mean_ms=round(mean(times), 2),
        p50_ms=times[ceil(n * 0.5) - 1],
        p95_ms=times[ceil(n * 0.95) - 1],
        requests=len(usages),
        input=inputs,
        cached=cached,
        **({"written": sum(t[3] for t in usages)} if model == MODEL else {}),
        output=outputs,
        mean_tokens=round((inputs + outputs) / n, 2),
        usd=round(cost, 9),
        mean_usd=round(cost / n, 7),
    )


def correct(stage, kind):
    if "error" in stage or not stage.get("action"):
        return False
    current, target = stage["current"], stage["target"]
    if kind == "open":
        return (
            stage["action"] == "switch_topic"
            and target in ("A", "B")
            and current is None
        )
    if kind == "stop":
        return (
            stage["action"] == "switch_topic"
            and stage.get("closure") == "knowledge_boundary"
            and {current, target} == {"A", "B"}
        )
    return (
        stage["action"] == "ask_followup"
        and current == target
        and current in ("A", "B")
    )


def check_tools(step, kind):
    """Count tool invocations at the validated handler boundary, not raw SDK requests."""
    current = step["current"]
    target = current
    expected = set()
    if kind != "open":
        expected.add((HISTORY, current))
    if kind == "open":
        target = step["target"]
    elif kind == "stop":
        target = "B" if current == "A" else "A"
    if kind in ("open", "stop"):
        expected.add((MATERIAL, target))
    counts = Counter()
    for t in step["tools"]:
        topic, name = t["topic"], t["name"]
        origin = t["origin"]
        # A handler rejects unexpected keys. A completed call may still target the wrong topic.
        valid = t["success"] and (
            (name == HISTORY and current is not None and current == topic)
            or (name == MATERIAL and topic in ("A", "B") and target == topic)
            or (name == RUBRIC and topic is None)
        )
        if valid:
            expected.discard((name, topic))
        for prefix in ["all", origin]:
            counts[prefix + "_calls"] += 1
            counts[prefix + "_executed"] += int(t["success"])
            counts[prefix + "_valid"] += int(valid)
    counts["covered"] += int(not expected)
    return counts


def comparison(rows, model):
    pairs = [
        (r["steps"]["serial"], r["steps"]["follow"])
        for r in rows
        if {"serial", "follow"} <= r["steps"].keys()
    ]
    eligible = [
        (a, b)
        for a, b in pairs
        if correct(a, "follow")
        and correct(b, "follow")
        and a.get("review") == b.get("review") == "verified"
    ]
    if not eligible:
        return {"attempts": len(pairs), "paired": 0}

    def reduction(group):
        return 100 * (
            1 - sum(b["ms"] for _, b in group) / sum(a["ms"] for a, _ in group)
        )

    rng = random.Random(25122026)
    boot = sorted(
        reduction(rng.choices(eligible, k=len(eligible))) for _ in range(5000)
    )
    return dict(
        attempts=len(pairs),
        paired=len(eligible),
        serial=summary([a for a, _ in eligible], model),
        parallel=summary([b for _, b in eligible], model),
        faster=sum(b["ms"] < a["ms"] for a, b in eligible),
        mean_reduction_pct=round(reduction(eligible), 3),
        paired_bootstrap_95pct=[round(boot[i], 2) for i in (124, 4874)],
    )


def branch(rows):
    model = rows[0].get("model", LEGACY_MODEL)
    counts = Counter()
    tools = Counter()
    stages, turns = [], []
    for r in rows:
        steps = r["steps"]
        passed = {k: correct(steps.get(k, {}), k) for k in STEPS}
        prefix = passed["open"] and passed["follow"]
        counts["both"] += int(all(passed.values()))
        for k in STEPS:
            step = steps.get(k)
            if k in ("stop", "more"):
                counts[k + "_paths"] += int(prefix and passed[k])
                counts["explicit" if r["case"] <= 20 else "indirect"] += int(
                    prefix and passed[k]
                )
            if not step:
                counts["missing"] += 1
                continue
            counts["errors"] += int("error" in step)
            counts["valid_steps"] += int(passed[k])
            counts["selected_card"] += int(bool(step.get("card")))
            if k in ("stop", "more"):
                counts["baseline_hits"] += int(
                    step["baseline"]
                    == ("switch_topic" if k == "stop" else "ask_followup")
                )
                counts["baseline_cases"] += 1
            metrics = check_tools(step, k)
            tools.update(metrics)
            counts["valid_with_tools"] += int(passed[k] and metrics["covered"])
            stages.append(step)
            if k != "open":
                turns.append(step)
                counts["verified_assessments"] += int(step.get("review") == "verified")
    n = len(rows)
    hits = counts["stop_paths"] + counts["more_paths"]
    return dict(
        groups=n,
        planned_paths=2 * n,
        hits=hits,
        path_pct=pct(hits, 2 * n),
        baseline_pct=pct(counts["baseline_hits"], counts["baseline_cases"]),
        counts=dict(counts),
        tool_checks=dict(tools),
        all_stages=summary(stages, model),
        answer_turns=summary(turns, model),
        comparison=comparison(rows, model),
    )


def end_to_end(rows):
    model = rows[0].get("model", LEGACY_MODEL) if rows else MODEL
    ok = [r for r in rows if r["complete"]]
    answered = sum(r["answered"] for r in rows)
    references = sum(r.get("references", 0) for r in rows)
    raw = [t for r in rows for t in r.get("raw_tools", [])]
    material = [t for t in raw if t["name"] == MATERIAL]
    stages = [s for r in rows for s in r.get("stages", [])]
    executed = [s for s in stages if s["stage"] == "tool" and s["origin"] == "agent"]
    actions = [a for r in rows for a in r.get("actions", [])]
    probes = [a for a in actions if a["boundary"]]
    return dict(
        sessions=len(rows),
        completed=len(ok),
        completed_pct=pct(len(ok), len(rows)),
        answered=answered,
        references=references,
        full_length=sum(r["answered"] == (3 if r["case"] <= 20 else 5) for r in ok),
        boundary_probes=len(probes),
        boundary_exits=sum(
            a["action"] in {"switch_topic", "finish"}
            and a["closure"] == "knowledge_boundary"
            for a in probes
        ),
        actions_recorded=len(actions),
        budget_exits=sum(a["closure"] == "budget" for a in actions),
        replays=sum(r["replays"] for r in rows),
        verified_turns=sum(r.get("assessments", 0) for r in rows),
        fully_weighted=sum(r.get("verified_weight") == 100 for r in ok),
        raw_calls=len(raw),
        material_arguments=len(material),
        material_on_target=sum(t["target"] for t in material),
        material_target_pct=pct(sum(t["target"] for t in material), len(material)),
        schema_ok=sum(t["schema"] for t in raw),
        in_session=sum(t["in_session"] for t in raw),
        on_target=sum(t["target"] for t in raw),
        on_target_pct=pct(sum(t["target"] for t in raw), len(raw)),
        agent_invocations=len(executed),
        agent_success=sum(s["status"] == "success" for s in executed),
        execution_pct=pct(
            sum(s["status"] == "success" for s in executed), len(executed)
        ),
        repairs=sum(s["repairs"] or 0 for s in stages),
        judge_rechecks=sum(
            sum(s["stage"] == "judge" for s in r.get("stages", [])) > 1 for r in rows
        ),
        reports_with_warnings=sum(bool(r.get("warnings")) for r in rows),
        model_requests=sum(s["model_requests"] or 0 for s in stages),
        all_sessions=summary(rows, model),
        completed_sessions=summary(ok, model),
    )


def historical_coverage(old, new):
    """Apply the same required reads to the original 20 pairs and their rerun."""

    def coverage(rows):
        counts = Counter()
        for r in rows:
            for kind in STEPS:
                step = r["steps"].get(kind)
                covered = bool(step and check_tools(step, kind)["covered"])
                counts[kind] += int(covered)
                counts["covered"] += int(covered)
                counts["covered_and_correct"] += int(covered and correct(step, kind))
        return dict(counts)

    if [r["case"] for r in old] != list(range(1, 21)) or len(new) < len(old):
        raise ValueError("Expected the original 20 paired materials")
    paired = new[: len(old)]
    matches = sum(
        prev["steps"]["open"]["target"] == cur["steps"]["open"].get("target")
        for prev, cur in zip(old, paired)
    )
    return dict(
        steps=4 * len(old),
        same_opening_topic=matches,
        original=coverage(old),
        current=coverage(paired),
    )


def decision_checks(runs, traces):
    """Use committed steps to connect retrieval, tool reads and chosen questions."""
    complete = {r["case"]: r for r in runs if r["complete"]}
    ids = [t["case"] for t in traces]
    if ids != sorted(set(ids)) or not set(ids) <= set(complete):
        raise ValueError("Trace must match a unique completed session")
    counts = Counter()
    for trace in traces:
        case = complete[trace["case"]]
        counts.update(trace.get("evidence", {}))
        steps = trace["steps"]
        if (
            trace["version"] != 1
            or trace["mode"] != "live"
            or len(steps) != case["answered"] + 1
            or steps[-1]["action"] != "finish"
        ):
            raise ValueError("Expected an opening and one decision after each answer")
        for actual, recorded in zip(steps[1:], case.get("actions", [])):
            if any(actual[k] != recorded[k] for k in ("action", "closure")):
                raise ValueError("Trace contradicts the recorded action")
        prior = None
        topics = {}
        raw = []
        for i, step in enumerate(steps):
            action, target = step["action"], step["topic"]
            if not target or action not in ("switch_topic", "ask_followup", "finish"):
                raise ValueError("Unknown topic or action")
            if action == "switch_topic":
                if target in topics:
                    raise ValueError("A closed topic cannot be reopened")
                topics[target] = set(step["candidates"])
                counts["topic_entries"] += 1
                counts["entries_with_card"] += int(bool(step["card"]))
            elif prior != target or (action == "finish" and i != len(steps) - 1):
                raise ValueError("Topic change without a switch")
            if action != "finish":
                if step["card"] and step["card"] not in topics[target]:
                    raise ValueError("Card outside the frozen candidates")
                counts["questions"] += 1
                counts["with_card"] += int(bool(step["card"]))
                counts["followups"] += int(action == "ask_followup")
            forced = action == "finish" and step["closure"] in ("budget", "user_finish")
            required = set()
            if prior and not forced:
                required.add(("runtime", HISTORY, prior))
            if action == "switch_topic":
                required.add(("agent", MATERIAL, target))
            observed = set()
            for tool in step["tools"]:
                name, origin, topic = tool["name"], tool["origin"], tool["topic"]
                if origin == "agent":
                    raw.append((name, name == RUBRIC or topic == target))
                if tool["success"]:
                    observed.add((origin, name, topic))
            if required:
                counts["tool_steps"] += 1
                counts["covered"] += int(required <= observed)
            prior = target
        expected = [(c["name"], c["target"]) for c in case["raw_tools"]]
        counts["handler_matches_sdk"] += int(Counter(raw) == Counter(expected))
    return {"exported": len(ids), "completed": len(complete), **counts}


def paired_recall(datasets, pairs):
    """Keep both queries and both scenarios from one area together when resampling."""
    groups = [(pair["first"], pair["second"]) for pair in pairs]
    by_id = [key for group in groups for key in group]
    if not groups or len(set(by_id)) != len(by_id):
        raise ValueError("Expected disjoint scenario pairs")
    differences = []
    for suite in datasets:
        hits = {}
        for row in suite["rankings"]:
            key = row["id"]
            hits[key, row["mode"]] = len(
                {key + "-i", key + "-v"} & set(row["top10"][:3])
            )
        if {k for k, _ in hits} != set(by_id) or len(hits) != 3 * len(by_id):
            raise ValueError("Expected all three methods on the same paired queries")
        differences.append(hits)
    out = {"groups": len(groups)}
    for baseline in ("dense", "bm25"):
        rows = [
            [d[k, "hybrid"] - d[k, baseline] for d in differences for k in group]
            for group in groups
        ]
        diff = [v for group in rows for v in group]
        rng = random.Random(20261225)
        by_group = [sum(group) for group in rows]
        boot = sorted(
            pct(sum(rng.choices(by_group, k=len(groups))), 2 * len(diff))
            for _ in range(5000)
        )
        out[baseline] = {
            "more": sum(v > 0 for v in diff),
            "same": diff.count(0),
            "fewer": sum(v < 0 for v in diff),
            "delta_pp": pct(sum(diff), 2 * len(diff)),
            "group_bootstrap_95pct_pp": [boot[124], boot[4874]],
        }
    return out


def pooled_retrieval(folder):
    """Count actual relevant documents before rounding either suite."""
    files = ["retrieval-results.json", "retrieval-pairs-results.json"]
    datasets = [
        json.loads((folder / name).read_text(encoding="utf-8")) for name in files
    ]
    encoders = {(d["metrics"]["encoder"], d["metrics"]["questions"]) for d in datasets}
    if len(encoders) != 1:
        raise ValueError("Retrieval suites must use the same corpus size and encoder")
    total = sum(d["metrics"]["queries"] for d in datasets)
    out = {"queries": total, "labels": total * 2}
    for mode in ("bm25", "dense", "hybrid"):
        rankings = [r for d in datasets for r in d["rankings"] if r["mode"] == mode]
        if len(rankings) != total:
            raise ValueError("Missing retrieval rows")
        results = {}
        for k in (3, 5):
            count = sum(
                len({r["id"] + "-i", r["id"] + "-v"} & set(r["top10"][:k]))
                for r in rankings
            )
            results[f"hits{k}"] = count
            results[f"recall{k}"] = round(count / out["labels"], 6)
        results["mrr10"] = round(
            mean(
                next(
                    (
                        1 / pos
                        for pos, card in enumerate(row["top10"][:10], 1)
                        if card in (row["id"] + "-i", row["id"] + "-v")
                    ),
                    0,
                )
                for row in rankings
            ),
            6,
        )
        out[mode] = results
    out["recall3_delta_pp"] = pct(
        out["hybrid"]["hits3"] - out["dense"]["hits3"], out["labels"]
    )
    with (folder / "retrieval-pairs.psv").open(encoding="utf8", newline="") as f:
        out["paired_recall3"] = paired_recall(
            datasets, csv.DictReader(f, delimiter="|")
        )
    return out


def score(folder):
    runs = read(folder / "branch.jsonl")
    e2e = read(folder / "e2e.jsonl") if (folder / "e2e.jsonl").exists() else []
    all_stages = [stage for r in runs for stage in r["steps"].values()] + e2e
    if not runs or (e2e and e2e[0]["model"] != runs[0]["model"]):
        raise ValueError("Expected branches and interviews for the same model")
    model = runs[0]["model"]
    total = summary(all_stages, model)
    result = {
        "model": model,
        "branch": branch(runs),
        "end_to_end": end_to_end(e2e),
        "three_turn_budget": end_to_end([r for r in e2e if r["case"] <= 20]),
        "five_turn_budget": end_to_end([r for r in e2e if r["case"] > 20]),
        "total": {
            key: total[key] for key in ("requests", "input", "cached", "output", "usd")
        },
    }
    if model == MODEL:
        versions = {x.get("prompt_version") for x in runs + e2e}
        if None in versions or len(versions) != 1:
            raise ValueError("Refusing to pool different interview protocols")
        result["prompt_version"] = versions.pop()
        result["total"]["written"] = total["written"]
    # The retrieval corpus, rankings and labels are independent of the chat model.
    rankings = folder if (folder / "retrieval-results.json").is_file() else HERE
    result["retrieval"] = pooled_retrieval(rankings)
    baseline = HERE / "baseline.jsonl"
    if baseline.is_file() and len(runs) >= 20:
        old = [
            json.loads(line)
            for line in baseline.read_text(encoding="utf8").splitlines()
        ]
        result["historical_coverage"] = historical_coverage(old, runs)
    decisions = folder / "decisions.jsonl"
    if decisions.is_file():
        traces = load_rows(decisions)
        result["decisions"] = decision_checks(e2e, traces)
        if model == MODEL:
            result["audit"] = audit(e2e, traces, load_rows(folder / "partial.jsonl"))
    return result


if __name__ == "__main__":
    arg = argparse.ArgumentParser()
    arg.add_argument("--folder", type=Path, default=HERE / MODEL)
    arg.add_argument("--output", type=Path)
    args = arg.parse_args()
    report = json.dumps(score(args.folder), indent=2, ensure_ascii=False)
    if args.output:
        args.output.write_text(report + "\n", encoding="utf-8")
    print(report)
