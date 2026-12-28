"""持久化面试状态机：模型提议动作，程序核验后原子提交。"""

import copy
from time import perf_counter

from .agent_tools import InterviewTools
from .transition import allowed_actions, validate
from . import memory
from .retrieval import plan_topics, practice_question
from .turns import advance
from .engine import ModelError
from .prompts import PROMPT_VERSION
from .rubric import RUBRIC
from .schemas import InterviewDecision
from .review import (
    demo_judgement as demo_judgement,
    judge as judge,
    reference_answers as reference_answers,
)
from .store import now, uid


def new_session(engine, workspace, body, weak_topics):
    topics = []
    for claim in workspace["analysis"]["claims"]:
        title = claim["topic"]
        if weak_topics and title not in weak_topics:
            continue
        topic = next((t for t in topics if t["title"] == title), None)
        if topic:
            topic["claim_ids"].append(claim["id"])
        elif len(topics) < 6:
            topics.append(
                {
                    "id": uid(),
                    "title": title,
                    "claim_ids": [claim["id"]],
                    "status": "unvisited",
                    "covered": [],
                    "gaps": [],
                    "contradictions": [],
                    "evidence": [],
                    "closure": None,
                    "reason": "",
                }
            )
    if not topics:
        raise ModelError("当前材料中没有可核对的复练主题，请重新分析材料。")
    session = {
        "id": uid(),
        "workspace_id": workspace["id"],
        "workflow_version": 2,
        "created_at": now(),
        "mode": body.mode,
        "demonstration": body.demonstration,
        "focus": body.focus,
        "source_session_id": body.source_session_id,
        "analysis_id": workspace["analysis"]["id"],
        "material_fingerprint": workspace["analysis"]["fingerprint"],
        "snapshot": copy.deepcopy(
            {
                "role": workspace["role"],
                "resume": workspace["resume"],
                "job": workspace["job"],
                "analysis": workspace["analysis"],
            }
        ),
        "rubric": copy.deepcopy(RUBRIC),
        "prompt_version": PROMPT_VERSION,
        "budget": {"total_turns": body.count, "max_topic_turns": body.max_topic_turns},
        "status": "active",
        "topics": topics,
        "current_topic_id": None,
        "questions": [],
        "turns": [],
        "trace": [],
        "report": None,
        "report_error": None,
    }
    t = perf_counter()
    session["plan"] = plan_topics(session, workspace)
    if selection := getattr(body, "selected_sources", None):
        from .knowledge import confirmed

        if body.mode != "live" or body.demonstration:
            raise ModelError("资料辅助出题仅用于个人工作区的真实面试。")
        session["plan"]["sources"] = confirmed(
            engine.store, workspace["id"], selection
        )["results"]
    session["plan"]["retrieval_ms"] = round((perf_counter() - t) * 1000)
    session["memory"] = (
        memory.collect(workspace, session) if getattr(body, "reuse", True) else []
    )
    decide(engine, session)
    return session


def close_topic(session, closure, reason):
    current = next(
        (t for t in session["topics"] if t["id"] == session["current_topic_id"]), None
    )
    if current:
        current.update(status="closed", closure=closure, reason=reason)


def end_interview(session, closure, reason):
    close_topic(session, closure, reason)
    session.update(
        status="awaiting_report", ended_at=now(), end_reason=reason, report_error=None
    )
    session["trace"].append(
        {
            "action": "finish",
            "topic_id": session["current_topic_id"],
            "reason": reason,
            "closure": closure,
            "tools": [],
            "created_at": now(),
        }
    )


def demo_decision(engine, session):
    tools = InterviewTools(engine, session)
    current = next(
        (t for t in session["topics"] if t["id"] == session["current_topic_id"]), None
    )
    count = (
        sum(t["question"]["topic_id"] == current["id"] for t in session["turns"])
        if current
        else 0
    )
    if current:
        tools.invoke(
            "read_topic_history", {"topic_id": current["id"]}, origin="runtime"
        )
    available = [t for t in session["topics"] if t["status"] == "unvisited"]
    action = (
        "ask_followup"
        if current and count < min(3, session["budget"]["max_topic_turns"])
        else "switch_topic"
        if available
        else "finish"
    )
    target = available[0] if action == "switch_topic" else current
    progress = {"covered": [], "gaps": [], "contradictions": [], "evidence": []}
    if current and session["turns"]:
        turn = session["turns"][-1]
        progress.update(
            gaps=["演示模式不判断实际技术水平。"],
            evidence=[{"turn_id": turn["id"], "quote": turn["answer"][:160]}],
        )
    question = None
    if action != "finish":
        tools.invoke(
            "read_material_evidence", {"topic_id": target["id"]}, origin="runtime"
        )
        claims = [
            c
            for c in session["snapshot"]["analysis"]["claims"]
            if c["id"] in target["claim_ids"]
        ]
        claim = max(claims, key=lambda c: len(c["quote"]))
        templates = [
            f"你提到「{claim['quote'][:80].rstrip('。')}」。请围绕{target['title']}说明你亲自实现的部分和验证方法。",
            f"围绕“{target['title']}”刚才的场景，请从一次输入进入系统开始，说明关键调用和数据如何流转。",
            f"围绕“{target['title']}”刚才的实现，哪个失败场景最值得验证？请说明触发方式、预期结果和实际证据。",
        ]
        question = {
            "text": templates[0 if action == "switch_topic" else count],
            "topic": target["title"],
            "source_quote": claim["quote"],
            "intent": "逐步核对真实实现与能力边界。",
            "criteria": ["具体个人动作", "实现与验证证据"],
        }
        options = session.get("plan", {}).get("candidates", {}).get(target["id"], [])
        first = practice_question(claim["quote"], options)
        if action == "switch_topic" and first:
            question.update(
                card_id=first["id"],
                text=f"结合你在「{target['title']}」中的工作，{first['text']}",
            )
    session["_step_tool_events"] = tools.events
    closes = current is not None and action != "ask_followup"
    return {
        "action": action,
        "topic_id": target["id"],
        "reason": "从第一条项目经历开始，核对实际负责的部分。"
        if not current
        else "演示主题达到轮次阈值，转向其他主题或结束。"
        if closes
        else "演示规则继续核实细节。",
        "closure": "no_progress" if closes else None,
        "question": question,
        "progress": progress,
    }


def decide(engine, session):
    exposed, reused = (
        memory.candidate(session)
        if "ask_followup" in allowed_actions(session)
        else (None, None)
    )
    if reused:
        current = session["current_topic_id"]
        tools = InterviewTools(engine, session)
        tools.invoke("read_topic_history", {"topic_id": current}, origin="runtime")
        session["_step_tool_events"] = tools.events
        raw = InterviewDecision(
            action="ask_followup",
            topic_id=current,
            reason="复用同一材料、主题与回答线索下标记有效的追问。",
            question={
                "text": reused["text"],
                "topic": reused["topic"],
                "criteria": reused["criteria"],
                "intent": reused["intent"],
            },
        ).model_dump()
    else:
        raw = engine.call(
            session["workspace_id"],
            session["mode"],
            "interview",
            {"session": session},
            InterviewDecision,
            lambda: demo_decision(engine, session),
        )
    tools = session.pop("_step_tool_events", [])
    action, target_id = raw["action"], raw["topic_id"]
    topics = {t["id"]: t for t in session["topics"]}
    # The commit boundary also covers offline, cached and injected engine outputs.
    validate(session, raw, tools)
    current_id = session["current_topic_id"]
    progress = raw["progress"]
    question = raw["question"]
    if reused:
        question["origin_id"] = reused["id"]
    if current_id:
        current = topics[current_id]
        current.update(gaps=progress["gaps"], contradictions=progress["contradictions"])
        if progress["evidence"]:
            current["covered"] = list(
                dict.fromkeys(current["covered"] + progress["covered"])
            )
            current["evidence"] = (current["evidence"] + progress["evidence"])[-12:]
    if action != "ask_followup":
        close_topic(session, raw["closure"], raw["reason"])
    if action == "finish":
        session.update(
            status="awaiting_report", ended_at=now(), end_reason=raw["reason"]
        )
    else:
        topics[target_id]["status"] = "active"
        session["current_topic_id"] = target_id
        question.update(
            id=uid(),
            topic_id=target_id,
            topic=topics[target_id]["title"],
            follow_up_depth=sum(
                t["question"]["topic_id"] == target_id for t in session["turns"]
            ),
        )
        session["questions"].append(question)
    session["trace"].append(
        {
            "action": action,
            "topic_id": target_id,
            "exposed": exposed,
            "reused": reused["id"] if reused else None,
            "card_id": question.get("card_id") if question else None,
            "reason": raw["reason"],
            "closure": raw["closure"],
            "tools": tools,
            "loop": session.pop("_loop", None),
            "created_at": now(),
        }
    )


def answer_turn(engine, session, body):
    question = session["questions"][len(session["turns"])]
    session["turns"].append(
        {
            "id": uid(),
            "request_id": body.request_id,
            "question": copy.deepcopy(question),
            "answer": body.answer,
            **({"retained_quote": body.retained_quote} if body.retained_quote else {}),
            "created_at": now(),
        }
    )

    def route():
        if len(session["turns"]) >= session["budget"]["total_turns"]:
            end_interview(session, "budget", "本场题目预算已达到，仅评估实际作答内容。")
        else:
            decide(engine, session)

    advance(engine, session, route)
