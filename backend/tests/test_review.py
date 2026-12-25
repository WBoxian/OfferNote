import pytest

from app.engine import ModelError


from workflow_fixtures import completed


def valid_judge(session):
    from app.interview import demo_judgement

    raw = demo_judgement(session)
    reference = {
        "turn_id": session["turns"][0]["id"],
        "quote": session["turns"][0]["answer"][:30],
    }
    for score in raw["scores"]:
        score.update(score=3, reason="有具体回答依据。", evidence=[reference])
    for topic in raw["topics"]:
        turn = next(
            t
            for t in session["turns"]
            if t["question"]["topic_id"] == topic["topic_id"]
        )
        topic.update(
            score=2, evidence=[{"turn_id": turn["id"], "quote": turn["answer"][:30]}]
        )
    return raw


def test_model_scores_use_fixed_weights_and_verified_quotes(client, monkeypatch):
    from app.interview import judge

    _, s = completed(client, 2)
    s["mode"] = "live"
    raw = valid_judge(s)
    monkeypatch.setattr(client.app.state.engine, "live", lambda *_: raw)
    result = judge(client.app.state.engine, s)
    assert result["total_score"] == 75 and result["covered_weight"] == 100
    for score in raw["scores"][:2]:
        score["evidence"] = [
            {"turn_id": s["turns"][0]["id"], "quote": "候选人从未说过的话"}
        ]
    raw["strengths"] = [
        {
            "text": "编造的优点。",
            "evidence": [{"turn_id": "fake-turn", "quote": "虚构内容"}],
        }
    ]
    result = judge(client.app.state.engine, s)
    assert result["total_score"] is None and result["covered_weight"] == 50
    assert result["scores"][0]["score"] is None and result["strengths"] == []
    assert not result["evidence_repaired"]
    assert any("仍有引文无法核对" in warning for warning in result["warnings"])


def test_judge_repairs_nonliteral_quotes_before_discarding_scores(client, monkeypatch):
    import copy
    from app.interview import judge

    _, s = completed(client, 2)
    s["mode"] = "live"
    valid = valid_judge(s)
    invalid = copy.deepcopy(valid)
    for score in invalid["scores"]:
        score["evidence"][0]["quote"] = "我负责……并验证。"
    judge_contexts = []

    def respond(stage, context, _schema):
        if stage == "judge":
            judge_contexts.append(context)
            return copy.deepcopy(
                valid if context.get("evidence_corrections") else invalid
            )
        return {
            "answers": [
                {
                    "turn_id": t["turn_id"],
                    "answer": "学习示范：说明接口输入输出，并用失败场景和状态断言验证实现是否符合预期。",
                    "key_points": ["明确契约"],
                    "pitfalls": [],
                }
                for t in context["turns"]
            ]
        }

    monkeypatch.setattr(client.app.state.engine, "live", respond)
    result = judge(client.app.state.engine, s)
    assert result["total_score"] == 75 and result["covered_weight"] == 100
    assert len(judge_contexts) == 2
    assert judge_contexts[1]["evidence_corrections"]
    assert result["evidence_repaired"]
    assert any("引用通过原文核验" in warning for warning in result["warnings"])


def test_judge_rejects_duplicate_dimensions_and_unasked_topics(client, monkeypatch):
    from app.interview import judge

    _, s = completed(client, 2)
    s["mode"] = "live"
    raw = valid_judge(s)
    monkeypatch.setattr(client.app.state.engine, "live", lambda *_: raw)
    raw["scores"][1]["dimension"] = raw["scores"][0]["dimension"]
    with pytest.raises(ModelError, match="维度"):
        judge(client.app.state.engine, s)
    raw["scores"][1]["dimension"] = "implementation"
    raw["topics"][0]["topic_id"] = "unasked-topic"
    with pytest.raises(ModelError, match="未作答"):
        judge(client.app.state.engine, s)


def test_judge_does_not_receive_interviewer_progress_or_decisions(client, monkeypatch):
    from app.interview import judge

    _, s = completed(client, 2)
    s["mode"] = "live"
    s["demonstration"] = True
    s["demonstration_drafts"] = {"private": "candidate-only scenario"}
    captured = {}

    def evaluate(_stage, context, _schema):
        captured.update(context)
        return valid_judge(s)

    monkeypatch.setattr(client.app.state.engine, "live", evaluate)
    judge(client.app.state.engine, s)
    assert "demonstration" not in captured and "demonstration_drafts" not in captured
    assert "trace" not in captured and "current_topic_id" not in captured
    assert all(set(topic) == {"id", "title"} for topic in captured["topics"])
    assert all("feedback" not in turn for turn in captured["turns"])
    assert all("id" not in turn["question"] for turn in captured["turns"])
