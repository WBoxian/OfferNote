"""Cooperative cancellation for local ASGI workers, including synchronous SDK clients."""

from contextlib import contextmanager, suppress
from contextvars import ContextVar
import re
from threading import Event, RLock

from starlette.datastructures import Headers
from starlette.responses import JSONResponse

ACTIVE = ContextVar("active_job", default=None)
JOB_ID = re.compile(r"[a-zA-Z0-9_-]{8,90}")


class Stopped(Exception):
    def __init__(self):
        super().__init__(
            "已停止，未写入本次结果。已发给服务商的请求仍可能计费，请先核对记录。"
        )


class Job:
    def __init__(self):
        self.lock = RLock()
        self.halted = Event()
        self.clients = []
        self.committed = False

    def cancel(self):
        with self.lock:
            if self.committed:
                return False
            self.halted.set()
            targets = list(self.clients)
        for client in targets:
            with suppress(Exception):
                client.close()
        return True


def check():
    current = ACTIVE.get()
    if current and current.halted.is_set():
        raise Stopped()


def attach(client):
    current = ACTIVE.get()
    if current:
        with current.lock:
            check()
            current.clients.append(client)


@contextmanager
def committing():
    """Serialize a cancellation against the final SQLite transaction."""
    job = ACTIVE.get()
    if not job:
        yield
        return
    with job.lock:
        check()
        yield
        job.committed = True


class Jobs:
    def __init__(self):
        self.lock = RLock()
        self.active = {}

    @contextmanager
    def track(self, workspace, request):
        key = (workspace, request)
        job = Job()
        with self.lock:
            if key in self.active:
                raise DuplicateJob()
            self.active[key] = job
        token = ACTIVE.set(job)
        try:
            yield job
        finally:
            ACTIVE.reset(token)
            with self.lock:
                self.active.pop(key, None)

    def cancel(self, workspace, request):
        with self.lock:
            job = self.active.get((workspace, request))
        return bool(job and job.cancel())


class DuplicateJob(Exception):
    pass


class TrackRequests:
    """Only long-running, workspace-scoped POSTs from the UI opt into stop controls."""

    def __init__(self, app, jobs):
        self.app, self.jobs = app, jobs

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["method"] == "POST":
            header = Headers(scope=scope).get("x-offernote-job")
            match = re.match(r"/api/workspaces/([^/]+)/", scope["path"])
            if header and match and JOB_ID.fullmatch(header):
                try:
                    with self.jobs.track(match[1], header):
                        return await self.app(scope, receive, send)
                except DuplicateJob:
                    return await JSONResponse({"detail": "请求正在处理。"}, 409)(
                        scope, receive, send
                    )
        return await self.app(scope, receive, send)
