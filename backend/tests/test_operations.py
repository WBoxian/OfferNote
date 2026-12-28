"""Exercise real ASGI requests, the SQLite lease and the commit barrier without model billing."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event
from types import SimpleNamespace

import pytest
from app import main, operations, turns
from app.store import Conflict, Store
from workflow_fixtures import prepared, session, submit


@pytest.mark.parametrize("use_ws", [True, False])
def test_cancel_answer_before_commit(client, monkeypatch, use_ws):
    workspace = prepared(client)
    s = session(client, workspace)
    root = f"/api/workspaces/{workspace['id']}"
    base = root + "/sessions/" + s["id"]
    before = client.get(root).json()["revision"]
    running, closed = Event(), Event()

    def slow_answer(*args):
        operations.attach(SimpleNamespace(close=closed.set))
        running.set()
        assert closed.wait(8)
        # Simulate a late model response even though the SDK was closed.
        s["status"] = "completed"

    monkeypatch.setattr(main, "answer_turn", slow_answer)
    key = "synthetic-answer-1"

    def send():
        return client.post(
            base + "/answers",
            headers={"X-OfferNote-Job": key},
            json={
                "answer": "我负责接入接口",
                "question_id": s["questions"][0]["id"],
                "request_id": "request-1",
            },
        )

    with ThreadPoolExecutor() as pool:
        future = pool.submit(send)
        assert running.wait(8)
        assert not client.post(f"/api/workspaces/other/jobs/{key}/cancel").json()[
            "stopped"
        ]
        assert send().status_code == 409
        if use_ws:
            with client.websocket_connect(root + "/sync") as sock:
                assert sock.receive_json()["revision"] == before
                sock.send_text("broken")
                sock.send_json({"type": "cancel", "id": key})
                assert sock.receive_json() == {
                    "type": "cancelled",
                    "id": key,
                    "stopped": True,
                }
        else:
            assert client.post(root + f"/jobs/{key}/cancel").json()["stopped"]
        result = future.result(timeout=8)
        assert result.status_code == 409 and "已停止" in result.json()["detail"]
    assert client.get(root + "/revision").json()["revision"] == before
    assert not client.get(root).json()["sessions"][-1]["turns"]
    assert not client.app.state.jobs.active
    assert not client.post(root + f"/jobs/{key}/cancel").json()["stopped"]


def test_cancel_background_review_and_retry(client, monkeypatch):
    w = prepared(client)
    s = submit(client, w, session(client, w))
    root = f"/api/workspaces/{w['id']}"
    finished = root + f"/sessions/{s['id']}/finish"
    entered, release = Event(), Event()

    def grade(*args):
        operations.attach(SimpleNamespace(close=release.set))
        entered.set()
        assert release.wait(8)
        return {"must_not_persist": True}

    with monkeypatch.context() as m, ThreadPoolExecutor() as pool:
        m.setattr(main, "judge", grade)
        job = pool.submit(client.post, finished)
        assert entered.wait(8)
        assert client.post(root + f"/jobs/report-{s['id']}/cancel").json()["stopped"]
        assert job.result().is_success
    s = client.get(root).json()["sessions"][-1]
    assert len(s["turns"]) == 1 and s["report"] is None
    assert s["status"] == "awaiting_report" and "已停止" in s["report_error"]
    assert client.post(finished).is_success
    assert client.get(root).json()["sessions"][-1]["status"] == "completed"


def test_renew_and_replace_lease(client, monkeypatch):
    store = client.app.state.store
    other = Store(store.path)
    renewed = Event()
    original = store.renew

    def heartbeat(key, owner):
        ok = original(key, owner)
        if ok:
            renewed.set()
        return ok

    w = prepared(client)
    monkeypatch.setattr(store, "renew", heartbeat)
    monkeypatch.setattr(store, "lease_seconds", 1.5)
    with store.reserve(w, "same") as first:
        assert renewed.wait(4)
        assert not other.renew("same", "stranger")
        with pytest.raises(Conflict), other.reserve(w, "same"):
            pass
        with store.connect() as db:
            db.execute("UPDATE leases SET expires=0 WHERE session='same'")
        assert not original("same", first)
        with other.reserve(w, "same") as replacement:
            assert replacement != first
            with pytest.raises(Conflict, match="租约"):
                store.save(w, w["revision"])
            assert other.renew("same", replacement)
            assert other.save(w, w["revision"])["revision"] == w["revision"] + 1
    with store.connect() as db:
        assert not db.execute("SELECT * FROM leases").fetchall()


def test_completed_job_not_cancellable(client):
    w = prepared(client)
    jobs = client.app.state.jobs
    with jobs.track(w["id"], "finished"):
        client.app.state.store.save(w, w["revision"])
        assert not jobs.cancel(w["id"], "finished")


def test_parallel_assessment_inherits_stop(monkeypatch):
    jobs = operations.Jobs()
    started, done = Event(), Event()

    def review(*args):
        operations.attach(SimpleNamespace(close=done.set))
        started.set()
        assert done.wait(5)
        operations.check()

    def decide():
        assert started.wait(5)
        assert jobs.cancel("w", "parallel")

    monkeypatch.setattr(turns, "assess", review)
    with jobs.track("w", "parallel"), pytest.raises(operations.Stopped):
        turns.advance(
            None, {"mode": "live", "workspace_id": "w", "turns": [{}]}, decide
        )
