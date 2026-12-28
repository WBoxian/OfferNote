"""One transition contract for live generation, replay, reuse and offline interviews."""

import re

from .engine import RejectedOutput
from .review import valid_refs


def decision_targets(session):
    """Expose legal action/ID pairs before generation, independently verified on commit."""
    return {
        action: [t["id"] for t in session["topics"] if t["status"] == "unvisited"]
        if action == "switch_topic"
        else [session["current_topic_id"]]
        for action in allowed_actions(session)
    }


def allowed_actions(session):
    if session["current_topic_id"] is None:
        return ["switch_topic"]
    can_switch = any(t["status"] == "unvisited" for t in session["topics"])
    actions = ["switch_topic" if can_switch else "finish"]
    count = sum(
        t["question"]["topic_id"] == session["current_topic_id"]
        for t in session["turns"]
    )
    if count < session["budget"]["max_topic_turns"]:
        actions.insert(0, "ask_followup")
    return actions


def normalized(text):
    return re.sub(r"[\W_]+", "", text.casefold())


def validate(session, raw, tools):
    """Never use a proposed action, quote, card or tool from another turn or topic."""
    action, target = raw["action"], raw["topic_id"]
    current = session["current_topic_id"]
    if target not in decision_targets(session).get(action, []):
        raise RejectedOutput(
            "topic_id",
            "invalid_target",
            "只能选择 allowed_targets 中的动作与主题组合，不能重开已访问的主题。",
        )
    progress = raw["progress"]
    if progress["evidence"] and not valid_refs(progress["evidence"], session, current):
        raise RejectedOutput(
            "progress.evidence",
            "unverified_quote",
            "主题判断的引文或回答编号无效。请逐字核对当前主题回答。",
        )
    if progress["covered"] and not progress["evidence"]:
        raise RejectedOutput(
            "progress.covered",
            "missing_evidence",
            "已核实维度缺少回答证据。无法逐字引用时请将 covered 和 evidence 一并留空。",
        )
    closes = current is not None and action != "ask_followup"
    if closes != (raw["closure"] is not None):
        raise RejectedOutput(
            "closure", "invalid_closure", "只有结束当前主题时才填写结束依据。"
        )
    question = raw["question"]
    if action == "finish":
        if question is not None:
            raise RejectedOutput(
                "question", "unexpected_question", "结束动作不能生成下一道问题。"
            )
        return
    if question is None:
        raise RejectedOutput(
            "question", "missing_question", "继续面试需要返回下一道问题。"
        )
    if question.get("card_id") and question["card_id"] not in {
        c["id"] for c in session.get("plan", {}).get("candidates", {}).get(target, [])
    }:
        raise RejectedOutput(
            "question.card_id",
            "unknown_card",
            "题库条目不属于本主题。请使用材料工具列出的编号或将 card_id 设为 null。",
        )
    if (
        question["source_quote"]
        and question["source_quote"] not in session["snapshot"]["resume"]
    ):
        raise RejectedOutput(
            "question.source_quote",
            "unverified_quote",
            "问题引用了冻结简历中不存在的内容。请逐字核对原文或省去引文。",
        )
    key = normalized(question["text"])
    if not key or any(normalized(q["text"]) == key for q in session["questions"]):
        raise RejectedOutput(
            "question.text",
            "repeated_question",
            "请依据尚未核实的细节提问，避免与已问问题重复。",
        )
    if (
        session["mode"] == "live"
        and action == "switch_topic"
        and not any(
            e["name"] == "read_material_evidence"
            and e["topic_id"] == target
            and e["status"] == "success"
            for e in tools
        )
    ):
        raise RejectedOutput(
            "topic_id",
            "missing_read",
            "请先用 read_material_evidence 成功读取新主题材料。",
        )
