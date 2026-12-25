from fastapi.responses import Response


def markdown_report(item, session):
    session_id = session["id"]
    result = session["report"]
    text = [
        f"# {item['name']} · 面试复盘",
        f"岗位：{item['role']}",
        f"模式：{session['mode']}",
        f"已回答 {result['answered']} / 预算 {result['planned']} 题",
        result["scope"],
        result["demo_notice"],
        "",
    ]
    if session.get("demonstration"):
        text.append("模型示范面试：虚构材料与示范作答，不评价使用者本人能力。")
    if session.get("workflow_version") == 2:
        text.extend(
            [
                "## 独立模型评审",
                result["summary"],
                f"参考综合分：{result['total_score'] if result['total_score'] is not None else '未形成有效综合分'}；已评估权重：{result['covered_weight']}%",
                f"评分契约：{result['rubric_version']}",
                *result["warnings"],
            ]
        )
        for score in result["scores"]:
            text.extend(
                [
                    f"### {score['label']}：{str(score['score']) + '/4' if score['score'] is not None else '未评估'}",
                    score["reason"],
                ]
            )
            text.extend(
                f"> 回答 {ref['turn_id'][:8]}：{ref['quote']}"
                for ref in score["evidence"]
            )
        for title, key in [("优点", "strengths"), ("待改进部分", "weaknesses")]:
            text.append(f"## {title}")
            for finding in result[key]:
                text.append(finding["text"])
                text.extend(
                    f"> 回答 {ref['turn_id'][:8]}：{ref['quote']}"
                    for ref in finding["evidence"]
                )
        text.append("## 改进计划")
        for improvement in result["improvements"]:
            text.extend(
                [
                    f"### {improvement['title']}",
                    improvement["detail"],
                    improvement["exercise"],
                ]
            )
        text.append("## 主题结束依据")
        text.extend(
            f"{topic['title']}：{topic['reason']}"
            for topic in session["topics"]
            if topic["status"] == "closed"
        )
    for index, turn in enumerate(session["turns"], 1):
        text.extend(
            [
                f"## {index}. {turn['question']['text']}",
                "### 我的回答",
                turn["answer"],
            ]
        )
        reference = next(
            (
                a
                for a in result.get("reference_answers", [])
                if a["turn_id"] == turn.get("id")
            ),
            None,
        )
        if reference:
            text.extend(
                [
                    "### 模型参考答案（学习示范，请结合实际核对）",
                    reference["answer"],
                    *[f"- {p}" for p in reference["key_points"]],
                    *[f"- 注意：{p}" for p in reference["pitfalls"]],
                ]
            )
        if session.get("workflow_version") != 2:
            feedback = turn["feedback"]
            verdict = {
                "supported": "证据充分",
                "partial": "待补充",
                "unverified": "未验证",
            }[feedback["verdict"]]
            text.extend(
                [
                    f"证据状态：{verdict}",
                    *feedback["gaps"],
                    f"下一步：{feedback['next_step']}",
                ]
            )
    return Response(
        "\n\n".join(text),
        media_type="text/markdown; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="interview-{session_id[:8]}.md"'
        },
    )
