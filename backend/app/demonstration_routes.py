"""One-shot and streaming synthetic answers, isolated from personal interviews."""

import threading
from fastapi import HTTPException
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool

from .operations import Stopped
from .engine import ModelError
from .schemas import DemonstrationAnswer, DemonstrationInput
from .demonstration import prepare as prepare_demonstration, save as save_demonstration
from .streaming import sse, stream_answer


def register_demonstrations(app, store, engine):
    demonstrating = set()
    demonstration_lock = threading.Lock()

    @app.post(
        "/api/workspaces/{workspace_id}/sessions/{session_id}/demonstration-answer"
    )
    def demonstration_answer(
        workspace_id: str, session_id: str, body: DemonstrationInput
    ):
        with demonstration_lock:
            if session_id in demonstrating:
                raise HTTPException(409, "正在生成本题示范回答，请稍后读取。")
            demonstrating.add(session_id)
        try:
            context, draft = prepare_demonstration(
                store, workspace_id, session_id, body.question_id
            )
            if draft:
                return draft
            result = engine.call(
                workspace_id,
                "live",
                "demonstration_answer",
                context,
                DemonstrationAnswer,
                lambda: {},
            )
            return save_demonstration(
                store, workspace_id, session_id, body.question_id, result["answer"]
            )
        finally:
            with demonstration_lock:
                demonstrating.discard(session_id)

    @app.post(
        "/api/workspaces/{workspace_id}/sessions/{session_id}/demonstration-answer/stream"
    )
    async def demonstration_answer_stream(
        workspace_id: str, session_id: str, body: DemonstrationInput
    ):
        context, draft = prepare_demonstration(
            store, workspace_id, session_id, body.question_id
        )
        with demonstration_lock:
            if session_id in demonstrating:
                raise HTTPException(409, "正在生成本题示范回答，请稍后读取。")
            demonstrating.add(session_id)

        async def generate():
            source = None
            try:
                if draft:
                    yield sse("done", **draft)
                    return
                yield sse("start", question_id=body.question_id)
                text = ""
                source = stream_answer(engine, workspace_id, context)
                async for delta in source:
                    text += delta
                    yield sse("delta", question_id=body.question_id, text=delta)
                saved = await run_in_threadpool(
                    save_demonstration,
                    store,
                    workspace_id,
                    session_id,
                    body.question_id,
                    text,
                )
                yield sse("done", **saved)
            except (Stopped, ModelError, HTTPException) as exc:
                yield sse(
                    "error",
                    message=exc.detail if isinstance(exc, HTTPException) else str(exc),
                )
            except Exception:
                yield sse(
                    "error", message="流式回答未完成保存，请重试；已有问答仍保留。"
                )
            finally:
                if source is not None:
                    await source.aclose()
                with demonstration_lock:
                    demonstrating.discard(session_id)

        return StreamingResponse(
            generate(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )
