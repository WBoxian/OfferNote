from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from pathlib import Path

from .checkpoints import Checkpoints
from .operations import committing


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def uid() -> str:
    return uuid.uuid4().hex


class Conflict(Exception):
    pass


class Store:
    """One JSON aggregate per workspace; revisions prevent lost concurrent writes."""

    lease_seconds = 60

    def __init__(self, path: str):
        self.lease = ContextVar("session_lease", default=None)
        self.path = path
        self.snapshots = Checkpoints(path)
        self.writes = threading.RLock()
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute(
                "CREATE TABLE IF NOT EXISTS workspaces (id TEXT PRIMARY KEY, revision INTEGER NOT NULL, data TEXT NOT NULL)"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS events (id TEXT PRIMARY KEY, workspace_id TEXT, created_at TEXT, data TEXT)"
            )
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS deleted (id TEXT PRIMARY KEY);
                CREATE TABLE IF NOT EXISTS sources (
                  wid TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
                  id TEXT NOT NULL, name TEXT NOT NULL, encoder TEXT NOT NULL,
                  parents INTEGER NOT NULL, children INTEGER NOT NULL,
                  body TEXT NOT NULL, vectors BLOB, PRIMARY KEY(wid,id), UNIQUE(wid,name)
                );
                CREATE TABLE IF NOT EXISTS leases (
                  session TEXT PRIMARY KEY, owner TEXT NOT NULL, expires REAL NOT NULL
                );
            """)

    @contextmanager
    def reserve(self, item, session_id, expected=None):
        """Claim one turn before model I/O, without holding an open transaction."""
        owner = uid()
        with self.connect() as conn:
            conn.execute("DELETE FROM leases WHERE expires<=?", (time.time(),))
            if not conn.execute(
                "INSERT OR IGNORE INTO leases VALUES (?,?,?)",
                (session_id, owner, time.time() + self.lease_seconds),
            ).rowcount:
                raise Conflict("正在处理本场面试的请求，请等待当前轮次结束。")
            row = conn.execute(
                "SELECT revision FROM workspaces WHERE id=?", (item["id"],)
            ).fetchone()
            if (
                not row
                or row["revision"] != item["revision"]
                or (expected is not None and expected != item["revision"])
            ):
                raise Conflict("工作区已变化，请刷新后重试。")
        done, lost = threading.Event(), threading.Event()

        def renew():
            while not done.wait(self.lease_seconds / 3):
                try:
                    if self.renew(session_id, owner):
                        continue
                except sqlite3.Error:
                    pass
                lost.set()
                return

        worker = threading.Thread(target=renew, name="offernote-lease", daemon=True)
        token = self.lease.set((session_id, owner, lost))
        worker.start()
        try:
            yield owner
        finally:
            self.lease.reset(token)
            done.set()
            worker.join(timeout=11)
            with self.connect() as conn:
                conn.execute(
                    "DELETE FROM leases WHERE session=? AND owner=?",
                    (session_id, owner),
                )

    def renew(self, session_id, owner):
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            current = time.time()
            return (
                conn.execute(
                    "UPDATE leases SET expires=? WHERE session=? AND owner=? AND expires>?",
                    (current + self.lease_seconds, session_id, owner, current),
                ).rowcount
                == 1
            )

    @contextmanager
    def connect(self):
        conn = sqlite3.connect(self.path, timeout=10)
        conn.execute("PRAGMA foreign_keys=ON")
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def create(
        self,
        name: str,
        role: str,
        resume: str = "",
        job: str = "",
        *,
        workspace_id: str | None = None,
        demo_role: str | None = None,
    ) -> dict:
        item = {
            "id": workspace_id or uid(),
            "demo_role": demo_role,
            "name": name,
            "role": role,
            "resume": resume,
            "job": job,
            "created_at": now(),
            "updated_at": now(),
            "analysis": None,
            "sessions": [],
            "revision": 0,
        }
        with self.writes:
            with self.connect() as conn:
                created = conn.execute(
                    "INSERT OR IGNORE INTO workspaces VALUES (?, ?, ?)",
                    (item["id"], 0, json.dumps(item, ensure_ascii=False)),
                ).rowcount
                if created:
                    conn.execute("DELETE FROM deleted WHERE id=?", (item["id"],))
            if created:
                self.snapshots.publish(item)
        return self.get(item["id"])

    def ensure_demos(self):
        from .demo import PROFILES

        # 仅迁移内置演示；个人工作区及其历史不参与清理。
        with self.connect() as conn:
            for key in ("product", "algorithm"):
                row = conn.execute(
                    "SELECT data FROM workspaces WHERE id=?", ("demo-" + key,)
                ).fetchone()
                if row and json.loads(row["data"]).get("demo_role") == key:
                    conn.execute(
                        "DELETE FROM events WHERE workspace_id=?", ("demo-" + key,)
                    )
                    conn.execute("DELETE FROM workspaces WHERE id=?", ("demo-" + key,))
        for key, profile in PROFILES.items():
            self.create(
                profile["name"],
                profile["role"],
                profile["resume"],
                profile["job"],
                workspace_id="demo-" + key,
                demo_role=key,
            )
        item = self.get("demo-development")
        if item.get("demo_role") == "development":
            sessions = [s for s in item["sessions"] if s["mode"] != "demo"]
            offline_analysis = item["analysis"] and item["analysis"]["mode"] == "demo"
            if sessions != item["sessions"] or offline_analysis:
                item["sessions"] = sessions
                if offline_analysis:
                    item["analysis"] = None
                self.save(item, item["revision"])

    def get(self, key: str) -> dict:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT data FROM workspaces WHERE id=?", (key,)
            ).fetchone()
        if not row:
            raise KeyError(key)
        return json.loads(row["data"])

    def list(self) -> list[dict]:
        with self.connect() as conn:
            rows = conn.execute("SELECT data FROM workspaces").fetchall()
        items = [json.loads(row["data"]) for row in rows]
        return sorted(items, key=lambda item: item["updated_at"], reverse=True)

    def revision(self, key):
        with self.connect() as conn:
            row = conn.execute(
                "SELECT revision FROM workspaces WHERE id=?", (key,)
            ).fetchone()
        return row["revision"] if row else None

    def resume(self, key):
        with self.writes:
            try:
                return {"source": "sqlite", "workspace": self.get(key)}
            except KeyError:
                pass
            with self.connect() as conn:
                if conn.execute("SELECT 1 FROM deleted WHERE id=?", (key,)).fetchone():
                    raise KeyError(key)
                snapshot = self.snapshots.latest(key)
                if not snapshot:
                    raise KeyError(key)
                source, item = snapshot
                result = conn.execute(
                    "INSERT OR IGNORE INTO workspaces SELECT ?,?,? WHERE NOT EXISTS (SELECT 1 FROM deleted WHERE id=?)",
                    (key, item["revision"], json.dumps(item, ensure_ascii=False), key),
                )
                if not result.rowcount:
                    raise Conflict("工作区已更新，请刷新后重试。")
            return {"source": source, "workspace": item}

    def save(self, item: dict, expected_revision: int) -> dict:
        item = {**item, "revision": expected_revision + 1, "updated_at": now()}
        with self.writes:
            with committing(), self.connect() as conn:
                if lease := self.lease.get():
                    conn.execute("BEGIN IMMEDIATE")
                    session_id, owner, lost = lease
                    if (
                        lost.is_set()
                        or not conn.execute(
                            "SELECT 1 FROM leases WHERE session=? AND owner=? AND expires>?",
                            (session_id, owner, time.time()),
                        ).fetchone()
                    ):
                        raise Conflict(
                            "任务租约已失效，未提交本次结果。请刷新后确认最新进度。"
                        )
                cursor = conn.execute(
                    "UPDATE workspaces SET revision=?,data=? WHERE id=? AND revision=?",
                    (
                        item["revision"],
                        json.dumps(item, ensure_ascii=False),
                        item["id"],
                        expected_revision,
                    ),
                )
                if cursor.rowcount != 1:
                    raise Conflict("材料或会话已被另一请求更新，请刷新后重试。")
            self.snapshots.publish(item)
        return item

    def delete(self, key: str):
        with self.writes:
            with self.connect() as conn:
                if not conn.execute(
                    "DELETE FROM workspaces WHERE id=?", (key,)
                ).rowcount:
                    raise KeyError(key)
                conn.execute("INSERT OR IGNORE INTO deleted VALUES (?)", (key,))
                conn.execute("DELETE FROM events WHERE workspace_id=?", (key,))
            self.snapshots.discard(key)

    def event(self, workspace_id: str, data: dict):
        event = {"id": uid(), "created_at": now(), **data}
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO events SELECT ?,?,?,? WHERE EXISTS (SELECT 1 FROM workspaces WHERE id=?)",
                (
                    event["id"],
                    workspace_id,
                    event["created_at"],
                    json.dumps(event, ensure_ascii=False),
                    workspace_id,
                ),
            )

    def events(self, key: str, *, model_only: bool = False) -> list[dict]:
        self.get(key)
        # 在 LIMIT 前过滤，避免工具细项挤掉真正有用量的模型记录。
        model_filter = (
            """
            AND json_extract(data, '$.mode') = 'live'
            AND json_extract(data, '$.stage') != 'tool'
            AND (
                json_extract(data, '$.tokens') > 0
                OR (
                    COALESCE(json_extract(data, '$.model_requests'), 1) > 0
                    AND (
                        json_extract(data, '$.tokens') IS NULL
                        OR COALESCE(json_extract(data, '$.usage_complete'), 1) = 0
                    )
                )
            )
        """
            if model_only
            else ""
        )
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT data FROM events WHERE workspace_id=? "
                + model_filter
                + " ORDER BY created_at DESC LIMIT 100",
                (key,),
            ).fetchall()
        return [json.loads(row["data"]) for row in rows]
