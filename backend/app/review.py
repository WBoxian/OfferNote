"""Independent report generation and verbatim evidence checks."""

from .engine import ModelError
from .prompts import PROMPT_VERSION
from .schemas import JudgeOutput, ReferenceAnswersOutput


def valid_refs(refs, session, topic_id=None):
    turns = {t["id"]: t for t in session["turns"]}
    return bool(refs) and all(
        ref["turn_id"] in turns
        and ref["quote"].strip()
        and ref["quote"] in turns[ref["turn_id"]]["answer"]
        and (
            topic_id is None
            or turns[ref["turn_id"]]["question"]["topic_id"] == topic_id
        )
        for ref in refs
    )


def demo_judgement(session):
    turns = session["turns"]
    ref = {"turn_id": turns[0]["id"], "quote": turns[0]["answer"][:120]}
    visited = [
        t
        for t in session["topics"]
        if any(x["question"]["topic_id"] == t["id"] for x in turns)
    ]
    return {
        "summary": "离线演示已完成。评分与技术优缺点需切换真实模型后验证。",
        "scores": [
            {
                "dimension": d["id"],
                "score": None,
                "reason": "演示规则不评判实际能力。",
                "evidence": [],
            }
            for d in session["rubric"]["dimensions"]
        ],
        "topics": [
            {
                "topic_id": t["id"],
                "score": None,
                "reason": "演示模式未评分。",
                "evidence": [],
            }
            for t in visited
        ],
        "strengths": [],
        "weaknesses": [],
        "improvements": [
            {
                "topic_id": turns[0]["question"]["topic_id"],
                "priority": "medium",
                "title": "用真实模型重新核验本轮表达",
                "detail": "此条仅为演示行动项，不判断真实薄弱点。",
                "exercise": "保留问题和原始回答，配置模型后重新面试并检查评审引用。",
                "evidence": [ref],
            }
        ],
    }


def reference_batch(engine, session, turns):
    result = engine.call(
        session["workspace_id"],
        "live",
        "reference_answers",
        {
            "role": session["snapshot"]["role"],
            "turns": [
                {
                    "turn_id": t["id"],
                    "question": t["question"]["text"],
                    "answer": t["answer"],
                }
                for t in turns
            ],
        },
        ReferenceAnswersOutput,
        lambda: {},
    )
    answers = {a["turn_id"]: a for a in result["answers"]}
    if len(result["answers"]) != len(turns) or answers.keys() != {
        t["id"] for t in turns
    }:
        raise ModelError("参考答案未覆盖对应题目，请重新生成。")
    return answers


def reference_answers(engine, session):
    """Reuse previously verified batches and never accept a partial or misbound batch."""
    report = session.get("report") or {}
    turns = session["turns"]
    answers = {a["turn_id"]: a for a in (report.get("reference_answers") or [])}
    pending = [t for t in turns if t["id"] not in answers]
    error = None
    if session["mode"] == "live":
        try:
            for i in range(0, len(pending), 4):
                answers.update(reference_batch(engine, session, pending[i : i + 4]))
        except ModelError as exc:
            error = str(exc)
    return [answers[t["id"]] for t in turns if t["id"] in answers], error


def invalid_judge_evidence(raw, session):
    """只返回错误字段位置，不把无效引用当作已核实证据。"""
    errors = []
    for key in ["scores", "topics", "strengths", "weaknesses", "improvements"]:
        for index, item in enumerate(raw[key]):
            if (
                key in ("scores", "topics")
                and item["score"] is None
                and not item["evidence"]
            ):
                continue
            if not valid_refs(item["evidence"], session, item.get("topic_id")):
                errors.append(f"{key}.{index}.evidence")
    return errors


def judge(engine, session):
    visited_ids = {t["question"]["topic_id"] for t in session["turns"]}
    visited = [t for t in session["topics"] if t["id"] in visited_ids]
    context = {
        "role": session["snapshot"]["role"],
        "job": session["snapshot"]["job"],
        "resume": session["snapshot"]["resume"],
        "rubric": session["rubric"],
        "topics": [{"id": t["id"], "title": t["title"]} for t in visited],
        "turns": [
            {
                "turn_id": t["id"],
                "question": {
                    "text": t["question"]["text"],
                    "topic_id": t["question"]["topic_id"],
                    "topic": t["question"]["topic"],
                },
                "answer": t["answer"],
            }
            for t in session["turns"]
        ],
    }
    raw = engine.call(
        session["workspace_id"],
        session["mode"],
        "judge",
        context,
        JudgeOutput,
        lambda: demo_judgement(session),
    )
    dimensions = session["rubric"]["dimensions"]
    if {s["dimension"] for s in raw["scores"]} != {d["id"] for d in dimensions}:
        raise ModelError("评审维度缺失或重复，请重试评审。")
    if (
        len(raw["topics"]) != len(visited)
        or {t["topic_id"] for t in raw["topics"]} != visited_ids
    ):
        raise ModelError("评审覆盖了未作答主题或遗漏实际作答主题，请重试。")
    warnings = []
    evidence_repaired = False
    invalid_fields = invalid_judge_evidence(raw, session)
    if session["mode"] == "live" and invalid_fields:
        try:
            candidate = engine.call(
                session["workspace_id"],
                "live",
                "judge",
                {
                    **context,
                    "previous_review": raw,
                    "evidence_corrections": {
                        "invalid_fields": invalid_fields,
                        "allowed_turn_ids": [t["id"] for t in session["turns"]],
                        "instruction": "前次评审中的引用未通过核验。依据原始 turns 重新评审并返回完整 JSON。"
                        "turn_id 只能使用 turns 中的回答 ID，不能使用问题 ID 或 topic_id；"
                        "quote 必须是对应回答中连续的原文短句，优先选 20–80 字符，不改写、不拼接、不加省略号。"
                        "previous_review 只是待修正候选，不是事实；不要求保留原评分。"
                        "确无依据时该评分用 null，或删除对应优缺点和建议，不得编造引用。",
                    },
                },
                JudgeOutput,
                lambda: {},
            )
            if (
                {s["dimension"] for s in candidate["scores"]}
                == {d["id"] for d in dimensions}
                and len(candidate["topics"]) == len(visited)
                and {t["topic_id"] for t in candidate["topics"]} == visited_ids
            ):
                raw = candidate
                evidence_repaired = not invalid_judge_evidence(raw, session)
            warnings.append(
                "评分证据已重新生成一次，引用通过原文核验。"
                if evidence_repaired
                else "已重新评审一次，仍有引文无法核对，仅保留有效部分。"
            )
        except ModelError:
            warnings.append("评分证据修正未完成，已按原文核验结果保留有效部分。")
    for score in raw["scores"] + raw["topics"]:
        topic_id = score.get("topic_id")
        if score["score"] is not None and not valid_refs(
            score["evidence"], session, topic_id
        ):
            score.update(
                score=None, reason="评分引文未通过核对，本项暂不计分。", evidence=[]
            )
            warnings.append("部分评分缺少有效回答引文，已改为未评估。")
        elif score["evidence"] and not valid_refs(score["evidence"], session, topic_id):
            score["evidence"] = []
    for key in ["strengths", "weaknesses", "improvements"]:
        validated = []
        for item in raw[key]:
            topic_id = item.get("topic_id")
            if (topic_id is not None and topic_id not in visited_ids) or not valid_refs(
                item["evidence"], session, topic_id
            ):
                warnings.append("已隐藏无法核对回答依据的评审结论或建议。")
            else:
                validated.append(item)
        raw[key] = validated
    score_map = {s["dimension"]: s for s in raw["scores"]}
    covered_weight = sum(
        d["weight"] for d in dimensions if score_map[d["id"]]["score"] is not None
    )
    total = (
        round(
            sum(
                score_map[d["id"]]["score"] / 4 * d["weight"]
                for d in dimensions
                if score_map[d["id"]]["score"] is not None
            )
            / covered_weight
            * 100
        )
        if covered_weight >= 60
        else None
    )
    for dimension in dimensions:
        score_map[dimension["id"]].update(
            label=dimension["label"], weight=dimension["weight"]
        )
    weak = [
        t["title"]
        for t in visited
        if next(x["score"] for x in raw["topics"] if x["topic_id"] == t["id"])
        in (0, 1, 2)
    ]
    if session["mode"] == "demo":
        weak = [t["title"] for t in visited]
    references, reference_error = reference_answers(engine, session)
    if reference_error:
        warnings.append("评分已完成，参考答案尚未齐全，可在复盘页单独补齐。")
    return {
        **raw,
        "evidence_repaired": evidence_repaired,
        "reference_answers": references,
        "reference_answers_error": reference_error,
        "scores": [score_map[d["id"]] for d in dimensions],
        "total_score": total,
        "covered_weight": covered_weight,
        "rubric_version": session["rubric"]["version"],
        "prompt_version": PROMPT_VERSION,
        "answered": len(session["turns"]),
        "planned": session["budget"]["total_turns"],
        "warnings": list(dict.fromkeys(warnings)),
        "actions": [i["title"] + "：" + i["exercise"] for i in raw["improvements"]],
        "weak_topics": weak,
        "groups": {"supported": [], "partial": [], "unverified": []},
        "scope": "仅评估已作答内容。引文校验只证明原文存在，技术正确性与实际贡献仍需人工复核。",
        "demo_notice": "离线规则演示不评分；演示复练主题不代表真实薄弱点。"
        if session["mode"] == "demo"
        else "模型参考评分，需结合实际代码、产物与人工审核。",
    }
