"""Concurrent, independent per-turn assessment. No scores reach the interviewing agent."""

from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from .operations import Stopped
from time import perf_counter
from pydantic import BaseModel, Field


class TurnAssessment(BaseModel):
    score: int | None = Field(ge=0, le=4, strict=True)
    quote: str = Field(max_length=300)
    reason: str = Field(min_length=2, max_length=400)
    next_practice: str = Field(max_length=300)


TURN_PROMPT = """你是单轮技术面试评审。只评估本题与本轮回答的匹配度。只描述候选人说出的内容，
不推断未展现的能力。按 0 至 4 的整数评分，从无关、提及概念、描述步骤、给出可核对实现到同时说明取舍和验证。
提供不超过 80 字的连续回答原文作为 quote，未能引用时 score=null 且 quote 为空。
reason 解释评分，next_practice 给一个复练建议。只返回 JSON。"""


def assess(engine, workspace_id, turn):
    start = perf_counter()
    payload = {"question": turn["question"]["text"], "answer": turn["answer"]}
    try:
        result = engine.call(
            workspace_id, "live", "turn_review", payload, TurnAssessment, lambda: {}
        )
        if not result["quote"].strip() or result["quote"] not in turn["answer"]:
            result = {"status": "unverified", "score": None}
        else:
            result["status"] = "verified"
    except Stopped:
        raise
    except Exception:
        # The end-of-interview judge independently reads the original transcript.
        result = {"status": "unavailable", "score": None}
    result["ms"] = round((perf_counter() - start) * 1000)
    return result


def advance(engine, session, decide):
    start = perf_counter()
    turn = session["turns"][-1]

    def route():
        entered = perf_counter()
        decide()
        return round((perf_counter() - entered) * 1000)

    if session["mode"] == "demo":
        decision_ms = route()
        result = {"status": "offline", "ms": 0, "score": None}
    elif getattr(engine, "parallel", True):
        with ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="turn-review"
        ) as worker:
            task = worker.submit(
                copy_context().run, assess, engine, session["workspace_id"], turn
            )
            decision_ms = route()
            result = task.result()
    else:
        result = assess(engine, session["workspace_id"], turn)
        decision_ms = route()
    session.setdefault("assessments", {})[turn["id"]] = result
    session["trace"][-1].update(
        decision_ms=decision_ms,
        review_ms=result["ms"],
        duration_ms=round((perf_counter() - start) * 1000),
        turn_id=turn["id"],
    )
