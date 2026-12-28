"""Review interview transcripts only after explicit preview and confirmation."""

import os
import re
from typing import Literal
from urllib.parse import urlsplit

import anyio
import httpx
from fastapi import HTTPException
from pydantic import BaseModel, Field

from .engine import ModelError
from .retrieval import bank, practice_question
from .schemas import ModeInput
from .store import now, uid

MAX_CHARS = 20000
MAX_PAIRS = 30


class Meeting(BaseModel):
    meeting_id: str = Field(min_length=1, max_length=128, pattern=r"^[\w.\-:]+$")


class Transcript(ModeInput):
    text: str = Field(min_length=5, max_length=MAX_CHARS)
    source: Literal["paste", "file", "mcp"] = "paste"


class Tip(BaseModel):
    number: int = Field(ge=1, le=MAX_PAIRS)
    quote: str = Field(min_length=1, max_length=220)
    advice: str = Field(min_length=2, max_length=350)


class Coaching(BaseModel):
    tips: list[Tip] = Field(min_length=1, max_length=MAX_PAIRS)


PROMPT = """阅读逐字稿中非空的回答。为每个提供的 number 提供一条改进建议。
原样保留 number。quote 必须是对应 answer 中连续且非空的短引文。advice 针对该回答指出一个信息缺口和可操作的补充方式。
不要编造经历、分数或数据。只返回 JSON。"""


def parse(text):
    turns = []
    role = None
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        marker = re.match(
            r"^(?:\[?\d{1,2}:\d\d(?::\d\d)?\]?\s*)?(面试官|问|Q|Interviewer|候选人|应聘者|答|A|Candidate)\s*[：:]\s*(.*)",
            line,
            re.I,
        )
        if marker:
            speaker, line = marker.groups()
            role = (
                "question"
                if speaker.lower() in ("面试官", "问", "q", "interviewer")
                else "answer"
            )
            if role == "question":
                turns.append({"number": len(turns) + 1, "question": "", "answer": ""})
        if not turns or role is None:
            raise HTTPException(
                422, "请按「面试官：问题」「候选人：回答」分行，第一行应是问题。"
            )
        turns[-1][role] = (turns[-1][role] + "\n" + line).strip()
    if not turns or len(turns) > MAX_PAIRS or any(not t["question"] for t in turns):
        raise HTTPException(422, "每次支持 1 至 30 组问答，请检查是否有空问题。")
    return turns


def review(engine, workspace_id, body):
    turns = parse(body.text)
    answered = [t for t in turns if t["answer"]]
    tips = {}
    if body.mode == "live" and answered:
        response = engine.call(
            workspace_id,
            "live",
            "transcript",
            {"turns": answered},
            Coaching,
            lambda: {},
        )
        tips = {t["number"]: t for t in response["tips"]}
        if (
            len(tips) != len(answered)
            or len(tips) != len(response["tips"])
            or any(
                t["number"] not in tips
                or not tips[t["number"]]["quote"].strip()
                or tips[t["number"]]["quote"] not in t["answer"]
                for t in answered
            )
        ):
            raise ModelError("复盘建议与原文引证不一致，请检查逐字稿后重试。")
    used = set()
    for turn in turns:
        query = turn["question"] + " " + turn["answer"][:240]
        match = practice_question(
            query, bank().search(query, limit=12)["results"], used
        )
        if match:
            used.add(match["id"])
        turn.update(tip=tips.get(turn["number"]), practice=match)
    return {
        "id": uid(),
        "created_at": now(),
        "source": body.source,
        "mode": body.mode,
        "turns": turns,
        "answered": len(answered),
    }


def connection():
    url = os.getenv("OFFERNOTE_MCP_URL", "").strip()
    target = urlsplit(url)
    if (
        not target.hostname
        or target.username
        or target.password
        or target.query
        or target.fragment
        or not (
            target.scheme == "https"
            or target.scheme == "http"
            and target.hostname in {"localhost", "127.0.0.1", "::1"}
        )
    ):
        raise HTTPException(503, "请在服务端配置 HTTPS 或本机 MCP 地址。")
    token = os.getenv("OFFERNOTE_MCP_TOKEN", "").strip()
    headers = {"Authorization": "Bearer " + token} if token else {}
    return url, headers


async def pull(meeting_id):
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    url, headers = connection()
    name = os.getenv("OFFERNOTE_MCP_TOOL", "get_transcript")
    field = os.getenv("OFFERNOTE_MCP_FIELD", "meeting_id")
    async with httpx.AsyncClient(
        headers=headers, follow_redirects=False, timeout=12, trust_env=False
    ) as http:
        async with streamable_http_client(url, http_client=http) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                cursor = None
                for _ in range(10):
                    listing = await session.list_tools(cursor=cursor)
                    tool = next(
                        (tool for tool in listing.tools if tool.name == name), None
                    )
                    if tool or not listing.nextCursor:
                        break
                    cursor = listing.nextCursor
                if not tool or field not in tool.inputSchema.get("properties", {}):
                    raise ValueError("unexpected tool schema")
                reply = await session.call_tool(name, {field: meeting_id})
                if reply.isError:
                    raise ValueError("tool error")
                text = (reply.structuredContent or {}).get("transcript")
                if not isinstance(text, str):
                    text = "\n".join(
                        part.text for part in reply.content if part.type == "text"
                    )
                return text.strip()


async def preview(body):
    try:
        with anyio.fail_after(20):
            text = await pull(body.meeting_id)
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(
            502, "无法读取会议记录，请检查 MCP 服务、授权、工具参数与会议编号。"
        ) from None
    if not text or len(text) > MAX_CHARS:
        raise HTTPException(
            422, "逐字稿为空或超过 20,000 字符，请手动截取需要复盘的部分。"
        )
    return {"text": text}
