"""Paired decision replay on the first failed answer of each synthetic interview.

Run this same script on both checkouts. Never retries or changes the source run.
Only the single next decision is sampled. The judge, UI and commit are out of scope.
"""

import argparse
from contextlib import closing, redirect_stdout
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
import sqlite3
import time

from live import Events
from meter import BASE_URL, BILLION, FOLDER, MODEL, Meter, RUN_FOLDER
from scenarios import profiles, workflows, scripted_answer
from score import read
from snapshots import load_session

ARMS = ("interview-v3.2", "interview-v3.3")
SOURCE = FOLDER / ARMS[0]


def failures(rows):
    return [r for r in rows if r.get("error") == "502 answers" and not r["complete"]]


def phase_for(index, arm):
    # Alternate which protocol goes first, including when case numbers have gaps.
    return 1 + (index + ARMS.index(arm)) % 2


def probe(conn, row, fixture):
    n, pos = row["case"], row["answered"]
    s = load_session(conn, row, fixture, "active")
    if (
        row["prompt_version"] != ARMS[0]
        or row["model"] != MODEL
        or s["prompt_version"] != ARMS[0]
        or s["memory"]
        or s["demonstration"]
        or len(s["questions"]) != pos + 1
        or pos + 1 >= s["budget"]["total_turns"]
    ):
        raise ValueError(f"Not an eligible pending decision: {n}")
    q = s["questions"][pos]
    # Use identical turn IDs and no clock-dependent fields in the paired copies.
    s["turns"].append(
        {
            "question": q,
            "answer": scripted_answer(n, fixture, pos, q),
            "id": sha256(f"decision-{n}-{pos}".encode()).hexdigest()[:32],
            "request_id": f"e2e-{n:03}-{pos}",
            "created_at": s["created_at"],
        }
    )
    digest = sha256(json.dumps(s, sort_keys=True).encode()).hexdigest()
    return s, digest


def measure(session, meter):
    from app.engine import Engine, ModelError
    from app.interview import decide

    events = Events()
    before = len(meter.samples)
    start = time.perf_counter()
    accepted = False
    try:
        decide(Engine(events), session)
        accepted = True
    except ModelError:
        pass
    ms = round((time.perf_counter() - start) * 1000)
    (event,) = [e for e in events.events if e["stage"] == "interview"]
    trace = session["trace"][-1] if accepted else {}
    return {
        "accepted": accepted,
        "action": trace.get("action"),
        "closure": trace.get("closure"),
        "repair": event["repairs"],
        "rejection_codes": [e["type"] for e in event["validation_errors"]],
        "model_requests": event["model_requests"],
        "usage": meter.samples[before:],
        "ms": ms,
    }


def main():
    arg = argparse.ArgumentParser(description=__doc__)
    arg.add_argument("--expected-version", required=True, choices=ARMS)
    arg.add_argument("--phase", type=int, required=True, choices=(1, 2))
    arg.add_argument("--live", action="store_true", required=True)
    arg.add_argument("--limit-usd", type=float, required=True)
    opt = arg.parse_args()
    arm = RUN_FOLDER.name
    if arm != opt.expected_version or not 0 < opt.limit_usd <= 10:
        arg.error("Check installed protocol and cumulative USD budget")
    if not os.getenv("OPENAI_API_KEY"):
        arg.error("Set OPENAI_API_KEY")
    rows = read(SOURCE / "e2e.jsonl")
    if len(rows) != 100:
        arg.error("Finish all 100 synthetic source interviews before replay")
    fixtures = profiles() + workflows()
    RUN_FOLDER.mkdir(parents=True, exist_ok=True)
    dest = RUN_FOLDER / "recovery.jsonl"
    seen = (
        {
            json.loads(line)["case"]
            for line in dest.read_text(encoding="utf8").splitlines()
        }
        if dest.exists()
        else set()
    )
    os.environ.update(
        OFFERNOTE_MODEL=MODEL,
        OFFERNOTE_BASE_URL=BASE_URL,
        OFFERNOTE_API_KEY=os.environ["OPENAI_API_KEY"],
        OFFERNOTE_MAX_TOKENS="4800",
        OFFERNOTE_REDIS_URL="",
        OFFERNOTE_DB=str(RUN_FOLDER / "isolated.sqlite3"),
    )
    from app import agent_loop  # noqa: F401

    meter = Meter(FOLDER / "billing.jsonl", opt.limit_usd)
    meter.install()
    url = (SOURCE / "e2e.sqlite3").resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(url, uri=True)) as conn:
        pending = [
            (r["case"], *probe(conn, r, fixtures[r["case"] - 1]))
            for i, r in enumerate(failures(rows))
            if r["case"] not in seen and phase_for(i, arm) == opt.phase
        ]
    for n, session, digest in pending:
        meter.scope = f"{arm}/recovery-{n}"
        start = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with open(os.devnull, "w") as mute, redirect_stdout(mute):
            result = measure(session, meter)
        result.update(
            case=n,
            utc=start,
            model=MODEL,
            phase=opt.phase,
            prompt_version=arm,
            input_sha256=digest,
        )
        with dest.open("a", encoding="utf8", newline="\n") as f:
            f.write(json.dumps(result, separators=(",", ":")) + "\n")
        print(
            arm,
            n,
            result["accepted"],
            "USD incl. holds",
            round(meter.spent / BILLION, 5),
            flush=True,
        )
        if meter.stop:
            raise SystemExit(
                "Stopped on budget or transport error. Check local ledger."
            )


if __name__ == "__main__":
    from filelock import FileLock, Timeout

    try:
        with FileLock(FOLDER / "billing.lock", timeout=0):
            main()
    except Timeout:
        raise SystemExit("Another live suite owns the shared ledger.") from None
