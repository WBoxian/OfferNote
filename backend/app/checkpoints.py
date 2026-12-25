"""Revisioned snapshots for one private workstation, never a shared response cache."""

import hashlib
import json
import logging
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock

from redis import Redis, RedisError

log = logging.getLogger(__name__)


class Checkpoints:
    def __init__(self, database):
        path = Path(database).resolve()
        self.folder = path.with_suffix(path.suffix + ".checkpoints")
        url = os.getenv("OFFERNOTE_REDIS_URL", "").strip()
        self.redis = (
            Redis.from_url(
                url,
                socket_connect_timeout=0.35,
                socket_timeout=0.45,
                retry_on_timeout=False,
            )
            if url
            else None
        )
        self.prefix = (
            "offernote:" + hashlib.sha256(str(path).encode()).hexdigest()[:16] + ":"
        )
        self.lock = Lock()

    def file(self, key):
        # Never use a workspace ID as a path component.
        return self.folder / (hashlib.sha256(key.encode()).hexdigest() + ".json")

    def publish(self, item):
        data = json.dumps(item, ensure_ascii=False, separators=(",", ":")).encode()
        key = item["id"]
        pending = None
        with self.lock:
            try:
                self.folder.mkdir(parents=True, exist_ok=True)
                with NamedTemporaryFile(dir=self.folder, delete=False) as f:
                    pending = Path(f.name)
                    f.write(data)
                    f.flush()
                    os.fsync(f.fileno())
                pending.replace(self.file(key))
            except OSError:
                log.warning(
                    "Local checkpoint unavailable. SQLite remains authoritative."
                )
            finally:
                if pending and pending.exists():
                    try:
                        pending.unlink(missing_ok=True)
                    except OSError:
                        log.warning("Unable to remove temporary checkpoint.")
            if self.redis:
                try:
                    self.redis.set(self.prefix + key, data, ex=86400)
                except RedisError:
                    log.warning("Redis unavailable, using local checkpoint.")

    def candidates(self, key):
        if self.redis:
            try:
                yield "redis", self.redis.get(self.prefix + key)
            except RedisError:
                pass
        try:
            yield "file", self.file(key).read_bytes()
        except OSError:
            pass

    def latest(self, key, min_revision=0):
        choice = None
        for source, raw in self.candidates(key):
            if not raw:
                continue
            try:
                data = json.loads(raw)
                if (
                    not isinstance(data, dict)
                    or data.get("id") != key
                    or not all(
                        isinstance(data.get(k), str)
                        for k in (
                            "name",
                            "role",
                            "created_at",
                            "updated_at",
                            "resume",
                            "job",
                        )
                    )
                    or "analysis" not in data
                    or not isinstance(data.get("sessions"), list)
                    or type(data.get("revision")) is not int
                    or data["revision"] < min_revision
                ):
                    continue
                choice = source, data
                min_revision = data["revision"] + 1
            except (ValueError, TypeError):
                continue
        return choice

    def discard(self, key):
        with self.lock:
            self.file(key).unlink(missing_ok=True)
            if self.redis:
                try:
                    self.redis.delete(self.prefix + key)
                except RedisError:
                    log.warning("Redis offline. Deleted workspace tombstoned locally.")
