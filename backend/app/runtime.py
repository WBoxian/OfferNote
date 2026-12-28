"""Local browser boundary and revision-only notifications. No interview content on the wire."""

import asyncio
import anyio
import json
from urllib.parse import urlsplit
from fastapi import WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers
from .operations import JOB_ID

DEV_ORIGINS = ["http://localhost:5173", "http://127.0.0.1:5173"]


class LocalBrowser:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        headers = Headers(scope=scope)
        host = headers.get("host", "")
        origin = headers.get("origin")
        scheme = "https" if scope["scheme"] in ("https", "wss") else "http"
        try:
            hostname = urlsplit("//" + host).hostname
        except ValueError:
            hostname = None
        if hostname not in {"127.0.0.1", "localhost", "::1", "testserver"} or (
            origin and origin != f"{scheme}://{host}" and origin not in DEV_ORIGINS
        ):
            if scope["type"] == "websocket":
                return await send({"type": "websocket.close", "code": 1008})
            return await JSONResponse(
                {"detail": "仅允许本机工作台访问。"}, status_code=403
            )(scope, receive, send)
        await self.app(scope, receive, send)


def register_runtime(app, store):
    @app.post("/api/workspaces/{key}/jobs/{job_id}/cancel")
    def stop(key: str, job_id: str):
        return {
            "stopped": bool(
                JOB_ID.fullmatch(job_id) and app.state.jobs.cancel(key, job_id)
            )
        }

    @app.get("/api/workspaces/{key}/revision")
    def revision(key: str):
        return JSONResponse(
            {"revision": store.revision(key)}, headers={"Cache-Control": "no-store"}
        )

    @app.post("/api/workspaces/{key}/resume")
    def restore(key: str):
        return store.resume(key)

    async def revisions(key):
        before = -1
        ticks = 0
        while True:
            rev = await run_in_threadpool(store.revision, key)
            if rev != before or ticks >= 30:
                yield {
                    "revision": rev,
                    "type": "heartbeat" if rev == before else "revision",
                }
                if rev is None:
                    return
                before, ticks = rev, 0
            await asyncio.sleep(0.5)
            ticks += 1

    @app.get("/api/workspaces/{key}/progress")
    async def progress(key: str, once: bool = False):
        async def stream():
            async for data in revisions(key):
                yield "data: " + json.dumps(data) + "\n\n"
                if once:
                    return

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )

    @app.websocket("/api/workspaces/{key}/sync")
    async def sync(socket: WebSocket, key: str):
        await socket.accept()

        async def send_updates():
            async for data in revisions(key):
                await socket.send_json(data)
            await socket.close()

        async def listen():
            while True:
                raw = await socket.receive_text()
                if len(raw) > 240:
                    continue
                try:
                    msg = json.loads(raw)
                except ValueError:
                    continue
                if isinstance(msg, dict) and msg.get("type") == "cancel":
                    job_id = msg.get("id")
                    if isinstance(job_id, str) and JOB_ID.fullmatch(job_id):
                        outcome = await run_in_threadpool(stop, key, job_id)
                        await socket.send_json(
                            {"type": "cancelled", "id": job_id, **outcome}
                        )

        async with anyio.create_task_group() as group:

            async def run(fn):
                try:
                    await fn()
                except (WebSocketDisconnect, OSError):
                    pass
                finally:
                    group.cancel_scope.cancel()

            group.start_soon(run, send_updates)
            group.start_soon(run, listen)
