"""Offline audit of development cost, formal runs and the paired failure experiment."""

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import re

from meter import BILLION, FOLDER, MODEL, charge
from recovery import ARMS, failures, phase_for
from score import correct, pct, read, summary
from trace_audit import load_rows


def totals(rows):
    values = list(rows)
    return {
        "settled": sum(bool(s["usage"]) for s in values),
        "tokens": [sum(s["usage"][i] for s in values if s["usage"]) for i in range(4)],
        "pending": sum(not s["usage"] for s in values),
        "reserved_nusd": sum(s["reserved_nusd"] for s in values),
    }


def cost(group):
    return charge(*group["tokens"]) + group["reserved_nusd"]


def ledger(records):
    # An unresolved reservation counts in full, but does not manufacture token usage.
    current = {}
    for row in records:
        key = row["id"]
        prior = current.get(key)
        if row["state"] == "hold":
            if prior or type(row["cost"]) is not int or row["cost"] <= 0:
                raise ValueError("Invalid reservation")
        elif row["state"] == "settled":
            if (
                not prior
                or prior["state"] != "hold"
                or prior["scope"] != row["scope"]
                or row["cost"] != charge(*row["usage"])
            ):
                raise ValueError("Settlement mismatch")
        else:
            raise ValueError("Unknown record")
        current[key] = row
    groups = defaultdict(list)
    for row in current.values():
        scope = row["scope"].rsplit("-", 1)[0]
        if not re.fullmatch(r"(?:interview-v[0-9.]+/)?(?:e2e|branch|recovery)", scope):
            raise ValueError("Unknown experiment")
        groups[scope].append(
            {
                "usage": row.get("usage"),
                "reserved_nusd": row["cost"] if row["state"] == "hold" else 0,
            }
        )
    return {name: totals(rows) for name, rows in sorted(groups.items())}


def matched_paths(rows):
    """Compare decisions after the same successful opening and follow-up."""
    pairs = {"stop": Counter(), "more": Counter()}
    for row in rows:
        steps = row["steps"]
        prefix = all(correct(steps.get(k, {}), k) for k in ("open", "follow"))
        for kind, expected in (("stop", "switch_topic"), ("more", "ask_followup")):
            step = steps.get(kind)
            if not prefix or not step or "baseline" not in step:
                continue
            model_ok = correct(step, kind)
            fixed_ok = step["baseline"] == expected
            group = pairs[kind]
            group["attempts"] += 1
            group["agent"] += int(model_ok)
            group["fixed"] += int(fixed_ok)
            group["agent_only"] += int(model_ok and not fixed_ok)
            group["fixed_only"] += int(fixed_ok and not model_ok)
    combined = Counter()
    for group in pairs.values():
        combined.update(group)
    n = combined["attempts"]
    return {
        "planned": 2 * len(rows),
        "matched": n,
        "excluded": 2 * len(rows) - n,
        "agent_hits": combined["agent"],
        "fixed_hits": combined["fixed"],
        "agent_pct": pct(combined["agent"], n),
        "fixed_pct": pct(combined["fixed"], n),
        "delta_pp": pct(combined["agent"] - combined["fixed"], n),
        "by_response": {k: dict(v) for k, v in pairs.items()},
    }


def paired(runs, attempts):
    ids = [r["case"] for r in failures(runs)]
    groups = {a: {} for a in ARMS}
    for r in attempts:
        key, arm = r["case"], r["prompt_version"]
        if (
            arm not in ARMS
            or key not in ids
            or key in groups[arm]
            or r["model"] != MODEL
            or r["phase"] != phase_for(ids.index(key), arm)
            or not re.fullmatch("[0-9a-f]{64}", r["input_sha256"])
            or r["accepted"]
            != (r["action"] in ("switch_topic", "ask_followup", "finish"))
            or not 0 <= r["repair"] <= 1
            or not 0 <= r["model_requests"] <= 4
        ):
            raise ValueError("Invalid or duplicate repair attempt")
        groups[arm][key] = r
    counts = dict.fromkeys(("both", "only_prior", "only_new", "neither", "unpaired"), 0)
    arms = {a: [] for a in ARMS}
    for key in ids:
        old, new = (groups[a].get(key) for a in ARMS)
        if not old or not new:
            counts["unpaired"] += 1
            continue
        if old["input_sha256"] != new["input_sha256"]:
            raise ValueError("Paired inputs differ")
        outcome = ("neither", "only_new", "only_prior", "both")[
            2 * old["accepted"] + new["accepted"]
        ]
        counts[outcome] += 1
        for a in ARMS:
            arms[a].append(groups[a][key])
    return {
        "eligible": len(ids),
        "outcome": counts,
        "paired": {
            a: {
                "accepted": sum(r["accepted"] for r in rows),
                "repairs": sum(r["repair"] for r in rows),
                "repaired_and_accepted": sum(
                    r["repair"] and r["accepted"] for r in rows
                ),
                "rejection_codes": dict(
                    Counter(code for r in rows for code in r["rejection_codes"])
                ),
                **summary(rows, MODEL),
            }
            for a, rows in arms.items()
        },
    }


def verify_settled(samples, group):
    if (
        len(samples) != group["settled"]
        or [sum(s[i] for s in samples) for i in range(4)] != group["tokens"]
        or sum(charge(*s) for s in samples) != charge(*group["tokens"])
    ):
        raise ValueError("Published usage does not reconcile with the ledger")


def report(folder, attempts, groups):
    e2e = read(folder / "e2e.jsonl")
    branches = read(folder / "branch.jsonl")
    if any(
        r["model"] != MODEL or r.get("prompt_version") != ARMS[0]
        for r in e2e + branches
    ):
        raise ValueError("A study cannot mix protocols or models")
    verify_settled([s for r in e2e for s in r["usage"]], groups[f"{ARMS[0]}/e2e"])
    verify_settled(
        [s for r in branches for step in r["steps"].values() for s in step["usage"]],
        groups[f"{ARMS[0]}/branch"],
    )
    for arm in ARMS:
        name = arm + "/recovery"
        samples = [
            s for r in attempts if r["prompt_version"] == arm for s in r["usage"]
        ]
        if name in groups or samples:
            verify_settled(samples, groups[name])
    total = sum(cost(g) for g in groups.values())
    open_cost = sum(g["reserved_nusd"] for g in groups.values())
    return {
        "model": MODEL,
        "tokens_order": ["input_total", "cached_input", "output", "cache_write"],
        "ledger_groups": groups,
        "settled_usd": (total - open_cost) / BILLION,
        "reserved_usd": open_cost / BILLION,
        "including_open_reservations_usd": total / BILLION,
        "matched_paths": matched_paths(branches),
        "recovery": paired(e2e, attempts),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--collect",
        action="store_true",
        help="Read private counts after both runs and write aggregates locally",
    )
    parser.add_argument("--folder", type=Path, default=Path(__file__).parent / MODEL)
    args = parser.parse_args()
    folder = FOLDER / ARMS[0] if args.collect else args.folder
    details, summary_file = folder / "paired.jsonl", folder / "study.json"
    if args.collect:
        groups = ledger(load_rows(FOLDER / "billing.jsonl"))
        attempts = []
        for arm in ARMS:
            path = FOLDER / arm / "recovery.jsonl"
            if path.exists():
                attempts.extend(load_rows(path))
        attempts.sort(key=lambda r: (r["case"], r["phase"]))
        result = report(folder, attempts, groups)
        details.write_text(
            "".join(json.dumps(r, separators=(",", ":")) + "\n" for r in attempts),
            encoding="utf8",
            newline="\n",
        )
        summary_file.write_text(
            json.dumps(result, indent=2) + "\n", encoding="utf8", newline="\n"
        )
    else:
        saved = json.loads(summary_file.read_text(encoding="utf8"))
        result = report(folder, load_rows(details), saved["ledger_groups"])
        if saved != result:
            raise ValueError("Summary differs from published data")
    print(json.dumps(result, indent=2))
