"""Race pairs of offline /answers requests against two ASGI apps sharing SQLite."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import json
import math
import os
from pathlib import Path
import platform
import sqlite3
import sys
from tempfile import TemporaryDirectory
from threading import Barrier, Lock
from time import perf_counter_ns
from unittest.mock import patch

from fastapi.testclient import TestClient

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "backend"))


def prepare(client):
    workspace = client.post("/api/practice").raise_for_status().json()
    root = f"/api/workspaces/{workspace['id']}"
    w = (
        client.post(root + "/sessions", json={"mode": "demo", "count": 4})
        .raise_for_status()
        .json()
    )
    session = w["sessions"][-1]
    return (
        root,
        root + "/sessions/" + session["id"] + "/answers",
        {
            "request_id": "request-one",
            "expected_revision": w["revision"],
            "question_id": session["questions"][0]["id"],
            "answer": "用相同的留出集对比混合与单路检索，逐条复核证据。",
        },
    )


def race(client, path, payload, barrier):
    barrier.wait(timeout=30)
    start = perf_counter_ns()
    reply = client.post(path, json=payload)
    elapsed = (perf_counter_ns() - start) / 1e6
    assert reply.status_code in (200, 409), reply.status_code
    return reply.status_code, elapsed


def run(database, *, waves=20, pairs=5):
    from app import main

    calls = Counter()
    lock = Lock()
    original = main.answer_turn

    def counted(engine, session, body):
        with lock:
            calls[session["id"]] += 1
        return original(engine, session, body)

    timings = []
    groups = {"same_key": Counter(), "two_edits": Counter()}
    workers = pairs * 2
    with ExitStack() as stack:
        clients = [
            stack.enter_context(TestClient(main.create_app(str(database))))
            for _ in range(2)
        ]
        stack.enter_context(patch.object(main, "answer_turn", counted))
        pool = stack.enter_context(ThreadPoolExecutor(max_workers=workers))
        for wave in range(waves):
            trials = [prepare(clients[0]) for _ in range(pairs)]
            gate = Barrier(workers)
            jobs = []
            for idx, (root, path, body) in enumerate(trials):
                same = (wave * pairs + idx) % 2 == 0
                alt = (
                    body
                    if same
                    else dict(
                        body,
                        request_id="request-two",
                        answer="提出另一个版本，先复核原始引文。",
                    )
                )
                futures = [
                    pool.submit(race, client, path, payload, gate)
                    for client, payload in zip(clients, (body, alt), strict=True)
                ]
                jobs.append((root, path, body, alt, futures, same))
            for root, path, body, alt, futures, same in jobs:
                codes, ms = zip(*(f.result(timeout=60) for f in futures), strict=True)
                timings.extend(ms)
                assert 200 in codes
                if not same:
                    assert sorted(codes) == [200, 409]
                group = groups["same_key" if same else "two_edits"]
                group["pairs"] += 1
                group["conflicts"] += codes.count(409)
                group["replay_responses"] += codes.count(200) - 1
                state = clients[0].get(root).raise_for_status().json()
                assert state["revision"] == body["expected_revision"] + 1
                session = state["sessions"][-1]
                (turn,) = session["turns"]
                winner = body if turn["request_id"] == body["request_id"] else alt
                assert turn["answer"] == winner["answer"]
                assert len(session["assessments"]) == 1
                replay = clients[1].post(path, json=winner).raise_for_status().json()
                assert replay == state
                assert calls[session["id"]] == 1
                group["single_execution"] += 1
                group["idempotent_retries"] += 1
        with clients[0].app.state.store.connect() as conn:
            assert conn.execute("SELECT count(*) FROM leases").fetchone()[0] == 0
        assert len(calls) == sum(calls.values()) == pairs * waves
    return stats(timings, groups, waves, workers)


def stats(samples, groups, waves, workers):
    ordered = sorted(samples)
    return {
        "mode": "offline-demo",
        "asgi_apps": 2,
        "clients_per_wave": workers,
        "waves": waves,
        "environment": {
            "system": platform.system(),
            "python": platform.python_version(),
            "sqlite": sqlite3.sqlite_version,
        },
        "requests": len(samples),
        "races": groups,
        "request_ms": {
            f"p{p}": round(ordered[math.ceil(len(samples) * p / 100) - 1], 2)
            for p in (50, 95, 99)
        },
    }


if __name__ == "__main__":
    with TemporaryDirectory(prefix="offernote-contention-") as tmp:
        database = Path(tmp) / "shared.sqlite3"
        os.environ.update(
            OFFERNOTE_DB=str(database),
            OFFERNOTE_API_KEY="",
            OFFERNOTE_REDIS_URL="",
            OFFERNOTE_MCP_URL="",
        )
        result = json.dumps(run(database), indent=2)
    (HERE / "contention-results.json").write_text(result + "\n", encoding="utf8")
    print(result)
