"""Practice and transcript endpoints, kept independent of model selection."""

from typing import Literal
from fastapi import HTTPException
from pydantic import BaseModel, Field

from .judge import Submission, grade, PROBLEMS
from . import demo
from .retrieval import bank
from .transcripts import Meeting, Transcript, preview, review


class LibraryQuery(BaseModel):
    q: str = Field(min_length=1, max_length=1800)
    mode: Literal["hybrid", "bm25", "dense"] = "hybrid"
    limit: int = Field(default=5, ge=1, le=20)


class Feedback(BaseModel):
    value: Literal["keep", "dismiss", "clear"]
    expected_revision: int = Field(ge=0)


def register_training(app, store, engine, get_session):
    @app.post("/api/practice", status_code=201)
    def practice():
        item = store.create(
            "离线练习 · Agent 开发", "Agent 应用开发工程师", demo.RESUME, demo.JOB
        )
        item["analysis"] = engine.analyze(item, "demo")
        return store.save(item, item["revision"])

    @app.post("/api/library")
    def library(body: LibraryQuery):
        # Queries can include résumé excerpts. Keep them out of URL access logs.
        return bank().search(body.q, body.limit, body.mode)

    @app.get("/api/problems")
    def problems():
        return PROBLEMS

    @app.post("/api/submissions")
    def submit(body: Submission):
        return grade(body)

    @app.put("/api/workspaces/{key}/sessions/{sid}/feedback/{qid}")
    def vote(key: str, sid: str, qid: str, body: Feedback):
        item = store.get(key)
        session = get_session(item, sid)
        if (
            session["status"] != "completed"
            or session.get("demonstration")
            or not any(
                t["question"]["id"] == qid and t["question"].get("follow_up_depth")
                for t in session["turns"]
            )
        ):
            raise HTTPException(409, "只能标记已结束的个人面试中作答过的追问。")
        votes = session.setdefault("feedback", {})
        if body.value == "clear":
            votes.pop(qid, None)
        else:
            votes[qid] = body.value
        return store.save(item, body.expected_revision)

    @app.post("/api/transcripts/preview")
    async def preview_meeting(body: Meeting):
        return await preview(body)

    @app.post("/api/workspaces/{key}/reviews", status_code=201)
    def review_transcript(key: str, body: Transcript):
        item = store.get(key)
        result = review(engine, key, body)
        item.setdefault("reviews", []).append(result)
        return store.save(item, item["revision"])

    @app.delete("/api/workspaces/{key}/reviews/{rid}")
    def delete_review(key: str, rid: str):
        item = store.get(key)
        remaining = [r for r in item.get("reviews", []) if r["id"] != rid]
        if len(remaining) == len(item.get("reviews", [])):
            raise KeyError(rid)
        item["reviews"] = remaining
        return store.save(item, item["revision"])
