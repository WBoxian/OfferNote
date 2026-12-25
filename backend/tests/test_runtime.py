"""Verify failure paths without paid calls or access to a user's Redis instance."""

from concurrent.futures import ThreadPoolExecutor
import json
import os
import threading

import pytest
from redis import RedisError
from starlette.websockets import WebSocketDisconnect

from app import main
from app.engine import ModelError
from app.store import Store
from workflow_fixtures import prepared, session


def test_streams_only_emit_revisions(client):
    item = prepared(client)
    base = "/api/workspaces/" + item["id"]
    progress = client.get(base + "/progress?once=true")
    assert progress.headers["content-type"].startswith("text/event-stream")
    assert json.loads(progress.text.removeprefix("data: ")) == {
        "revision": item["revision"],
        "type": "revision",
    }
    with client.websocket_connect(base + "/sync") as ws:
        assert ws.receive_json()["revision"] == item["revision"]
        session(client, item)
        assert ws.receive_json() == {
            "revision": item["revision"] + 1,
            "type": "revision",
        }
        client.delete(base)
        assert ws.receive_json()["revision"] is None


def test_reject_foreign_origins_before_dispatch(client):
    for headers in (
        {"Host": "untrusted.example"},
        {"Origin": "null"},
        {"Origin": "https://other.example"},
    ):
        assert (
            client.post("/api/submissions", headers=headers, json={}).status_code == 403
        )
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect(
                "/api/workspaces/demo-development/sync", headers=headers
            ):
                pass
    assert client.get(
        "/api/health", headers={"Origin": "http://127.0.0.1:5173"}
    ).is_success


def test_revisions_idempotency_and_failed_turn_rollback(client, monkeypatch):
    item = prepared(client)
    s = session(client, item)
    base = "/api/workspaces/" + item["id"]
    path = base + "/sessions/" + s["id"] + "/answers"
    body = {
        "request_id": "request-one",
        "answer": "先看链路日志再复现问题。",
        "question_id": s["questions"][0]["id"],
        "expected_revision": item["revision"],
    }
    before = client.get(base).json()
    calls = []
    real = main.answer_turn

    def fail(engine, scope, value):
        calls.append(value)
        scope["turns"].append({"partial": True})
        raise ModelError("invalid")

    monkeypatch.setattr(main, "answer_turn", fail)
    assert client.post(path, json=body).status_code == 409 and not calls
    body["expected_revision"] = before["revision"]
    assert client.post(path, json=body).status_code == 502
    assert client.get(base).json() == before
    entered = threading.Event()
    release = threading.Event()

    def wait(engine, scope, value):
        calls.append(value)
        entered.set()
        assert release.wait(6)
        real(engine, scope, value)

    monkeypatch.setattr(main, "answer_turn", wait)
    with ThreadPoolExecutor(1) as pool:
        first = pool.submit(client.post, path, json=body)
        assert entered.wait(5)
        try:
            assert client.post(path, json=body).status_code == 409
        finally:
            release.set()
        approved = first.result()
        assert approved.is_success
    assert client.post(path, json=body).json() == approved.json()
    assert client.post(path, json={**body, "answer": "不同内容"}).status_code == 409
    assert len(calls) == 2 and len(approved.json()["sessions"][0]["turns"]) == 1


def drop_row(store, key):
    # Simulate an accidental row loss. The intentional delete path creates a tombstone.
    with store.connect() as db:
        db.execute("DELETE FROM workspaces WHERE id=?", (key,))


def test_durable_session_offline_redis_and_delete_guard(client, monkeypatch):
    item = prepared(client)
    session(client, item)
    key = item["id"]
    store = client.app.state.store
    frozen = store.get(key)
    path = "/api/workspaces/" + key + "/resume"
    assert client.post(path).json() == {"source": "sqlite", "workspace": frozen}
    drop_row(store, key)

    class Broken:
        def get(self, *_):
            raise RedisError("offline")

        delete = get

        def set(self, *_, **kw):
            raise RedisError("offline")

    mirror = store.snapshots
    monkeypatch.setattr(mirror, "redis", Broken())
    assert client.post(path).json() == {"source": "file", "workspace": frozen}
    store.save(frozen, frozen["revision"])
    data = mirror.file(key).read_bytes()
    store.delete(key)
    assert not mirror.file(key).exists()
    mirror.file(key).write_bytes(data)
    assert client.post(path).status_code == 404


def test_refuse_cross_workspace_and_corrupt_files(tmp_path):
    store = Store(str(tmp_path / "local.sqlite3"))
    item = store.create("demo", "test")
    key = item["id"]
    drop_row(store, key)
    for bad in (
        "[",
        "null",
        json.dumps({**item, "id": "wrong"}),
        json.dumps({**item, "revision": -1}),
    ):
        store.snapshots.file(key).write_text(bad, encoding="utf8")
        with pytest.raises(KeyError):
            store.resume(key)


@pytest.mark.skipif(
    not os.getenv("OFFERNOTE_TEST_REDIS"), reason="needs disposable Redis"
)
def test_redis_and_file_revision_priority(tmp_path, monkeypatch):
    monkeypatch.setenv("OFFERNOTE_REDIS_URL", os.environ["OFFERNOTE_TEST_REDIS"])
    store = Store(str(tmp_path / "isolated.sqlite3"))
    mirror = store.snapshots
    item = store.create("demo", "test")
    key = item["id"]
    try:
        current = store.save({**item, "resume": "synthetic"}, 0)
        assert 0 < mirror.redis.ttl(mirror.prefix + key) <= 86400
        drop_row(store, key)
        assert store.resume(key) == {"source": "redis", "workspace": current}
        mirror.redis.set(mirror.prefix + key, json.dumps(item), ex=15)
        drop_row(store, key)
        assert store.resume(key) == {"source": "file", "workspace": current}
        store.delete(key)
        assert not mirror.redis.exists(mirror.prefix + key)
    finally:
        mirror.redis.delete(mirror.prefix + key)
