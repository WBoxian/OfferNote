from types import SimpleNamespace as Obj
import json
import pytest
from pydantic import BaseModel
from app.agent_loop import Loop, specifications
from app.agent_tools import InterviewTools
from app.context_window import compress
from app import context_window
from app.engine import Engine, ModelError
from app.usage import CURRENT_CALL, begin_call, end_call
from app.schemas import InterviewDecision
from app.transition import validate
from app.export import decision_trace


class Reply(BaseModel):
    selected: str


def call(name, arguments, key="fn1"):
    return Obj(id=key, function=Obj(name=name, arguments=arguments))


def reply(*requests, body=""):
    return Obj(
        choices=[
            Obj(
                finish_reason="tool_calls" if requests else "stop",
                message=Obj(content=body, tool_calls=list(requests)),
            )
        ]
    )


@pytest.fixture
def scenario():
    session = {
        "topics": [
            {"id": "t", "title": "检索", "status": "unvisited", "claim_ids": ["c"]}
        ],
        "snapshot": {
            "resume": "系统设计",
            "analysis": {
                "claims": [{"id": "c", "quote": "系统设计"}],
                "requirements": [],
            },
        },
        "rubric": {"score": "s"},
    }
    engine = Engine(None)
    tools = InterviewTools(engine, session)
    queue = []
    tool_modes = []

    def create(**kwargs):
        tool_modes.append(kwargs["tool_choice"])
        return queue.pop(0)

    client = Obj(chat=Obj(completions=Obj(create=create)))
    tool_id = "older"
    tools.recall[tool_id] = {"turn_id": tool_id, "answer": "旧原文"}
    loop = Loop(client, "严格检查", tools, specifications(session, [tool_id]))
    state, token = begin_call({"MODEL": "test", "MAX_TOKENS": "240"})
    try:
        yield loop, queue, tool_modes
    finally:
        end_call(state, token)


def test_loop_repair_and_native_calls_keep_context(scenario):
    loop, queue, modes = scenario
    queue.extend(
        [
            reply(call("read_material_evidence", '{"topic_id":"bad"}')),
            reply(
                call("read_material_evidence", '{"topic_id":"t"}', "corrected"),
                call("read_turn", '{"turn_id":"older"}', "history"),
            ),
            reply(body="unparseable"),
            reply(body='{"selected":"t"}'),
        ]
    )
    out = Engine(None).structured_run(loop, {"goal": "ask one"}, Reply)
    assert out["selected"] == "t"
    assert modes == ["auto", "auto", "none", "none"]
    assert [r["status"] for r in loop.tools.events] == ["error", "success", "success"]
    assert json.loads(loop.messages[1]["content"])["goal"] == "ask one"
    assert "旧原文" in next(
        m["content"] for m in loop.messages if m.get("tool_call_id") == "history"
    )
    assert "旧原文" not in str(loop.tools.events)


@pytest.mark.parametrize(
    "name,args",
    [
        ("read_turn", '{"turn_id":"other"}'),
        ("read_scoring_rubric", "not-json"),
        ("read_material_evidence", '{"topic_id":"t","path":"extra"}'),
        ("other", "{}"),
    ],
)
def test_bad_calls_return_observation_without_read(scenario, name, args, monkeypatch):
    loop, _, _ = scenario
    monkeypatch.setattr(
        loop.tools, "invoke", lambda *a: pytest.fail("should not invoke")
    )
    assert "error" in json.loads(loop.observation(call(name, args)))


@pytest.mark.parametrize("fault", ["duplicate", "limit", "inconsistent", "overflow"])
def test_fail_closed(scenario, monkeypatch, fault):
    loop, queue, modes = scenario

    def tool(n):
        return call("read_material_evidence", '{"topic_id":"t"}', str(n))

    if fault == "duplicate":
        queue.extend([reply(tool(1), tool(1))])
    elif fault == "limit":
        queue.extend([reply(tool(i)) for i in range(3)])
    elif fault == "overflow":
        queue.append(reply(*(tool(i) for i in range(7))))
    else:
        monkeypatch.setattr(loop.tools, "invoke", lambda *_: '{"topic_id":"other"}')
        queue.append(reply(tool(0)))
    with pytest.raises(ModelError):
        loop.run("test")
    assert len(modes) <= 3 and len(loop.tools.events) <= 2


def test_exact_evidence_restores_full_history_on_fault(monkeypatch):
    turns = [
        {
            "answer": "我做过指标设计。评审当天同事们把两套方案放在一起做了直观的演示方便大家比较差异。只有拿到书面许可才能上线。等待复核。",
            "turn_id": str(i),
        }
        for i in range(4)
    ]
    topic = {"evidence": [{"turn_id": "0", "quote": "只有拿到书面许可才能上线"}]}
    window = compress(turns, topic, threshold=20)
    assert "书面许可" in window.entries[0]["answer"]
    assert window.entries[-1] == turns[-2] and turns[-1] not in window.entries
    assert "1" in window.omitted
    monkeypatch.setattr(context_window, "extract", lambda *a: "遗漏的摘要")
    result = compress(turns, topic, threshold=20)
    assert result.entries == turns[:-1] and result.metrics["restored"] == 2


def test_trace_never_copies_model_or_tool_text():
    private = "never-export-this"
    record = decision_trace(
        {
            "mode": "live",
            "topics": [],
            "trace": [
                {
                    "action": "finish",
                    "loop": {
                        "prior_chars": 44,
                        "sent_chars": private,
                        "raw": private,
                        "model_ms": [14, private],
                    },
                    "tools": [
                        {"name": "read_turn", "args": private, "output": private}
                    ],
                }
            ],
        }
    )
    assert private not in json.dumps(record)
    assert record["steps"][0]["loop"] == {"prior_chars": 44, "model_ms": [14]}


def test_manual_retention_is_verbatim_and_part_of_the_idempotency_key(client):
    from workflow_fixtures import prepared, session

    w = prepared(client)
    s = session(client, w)
    url = f"/api/workspaces/{w['id']}/sessions/{s['id']}/answers"
    quote = "数据先经过审核，再按城市划分给不同的人处理。"
    payload = dict(
        question_id=s["questions"][0]["id"],
        answer="我的分工如下。" + quote + "这样便于复查。",
        request_id="marked-001",
    )
    for bad in ("数据按城市划分", " ", "字" * 321):
        assert (
            client.post(url, json=dict(payload, retained_quote=bad)).status_code == 422
        )
    ok = dict(payload, retained_quote=quote)
    for _ in range(2):
        result = client.post(url, json=ok)
        assert result.status_code == 200
        turns = result.json()["sessions"][-1]["turns"]
        assert [t["retained_quote"] for t in turns] == [quote]
    assert client.post(url, json=payload).status_code == 409
    assert quote not in str(decision_trace(result.json()["sessions"][-1]))


def test_first_short_decision_and_multi_sentence_excerpt_survive():
    detail = "当时库里保存的样例分为日常样例和从工单里整理的异常输入两类。第一份表交给业务同事完成复查，第二份表由值班人员按时间排序。"
    raw = "先说背景。转为人工。" + detail + "这就是过程。"
    history = [{"turn_id": str(i), "answer": raw} for i in range(4)]
    result = compress(
        history, {}, threshold=1, marked=[{"turn_id": "0", "quote": detail}]
    )
    assert detail in result.entries[0]["answer"]
    assert detail not in result.entries[1]["answer"]
    assert "转为人工。" in result.entries[1]["answer"]
    assert result.entries[-1] == history[-2]


def opening(loop):
    loop.tools.session.update(
        mode="live",
        questions=[],
        current_topic_id=None,
        turns=[],
        budget={"total_turns": 5, "max_topic_turns": 3},
    )
    return {
        "action": "switch_topic",
        "topic_id": "t",
        "reason": "先核对技术方案。",
        "question": {
            "text": "请说明这个系统的设计依据。",
            "topic": "检索",
            "intent": "设计",
            "criteria": ["事实", "范围"],
        },
    }


def decide(loop):
    return Engine(None).structured_run(
        loop,
        {},
        InterviewDecision,
        verify=lambda raw: validate(loop.tools.session, raw, loop.tools.events),
    )


def test_missing_read_can_use_remaining_tool_budget_during_repair(scenario):
    loop, queue, modes = scenario
    draft = json.dumps(opening(loop))
    queue.extend(
        [
            reply(body=draft),
            reply(call("read_material_evidence", '{"topic_id":"t"}')),
            reply(body=draft),
        ]
    )
    assert decide(loop)["topic_id"] == "t"
    assert modes == ["auto"] * 3 and loop.rounds == 1
    assert "missing_read" in loop.messages[3]["content"]
    assert CURRENT_CALL.get()["repairs"] == 1


def test_second_bad_transition_stops_without_persisting_candidate_text(scenario):
    loop, queue, modes = scenario
    draft = opening(loop)
    draft["question"]["source_quote"] = "绝对不应被记入日志的模型内容"
    queue.extend([reply(body=json.dumps(draft))] * 2)
    with pytest.raises(ModelError, match=r"question\.source_quote") as exc:
        decide(loop)
    state = CURRENT_CALL.get()
    assert len(modes) == 2 and state["repairs"] == 1
    assert state["validation_errors"] == [
        {"path": "question.source_quote", "type": "unverified_quote"}
    ]
    assert draft["question"]["source_quote"] not in str(exc.value)
    assert not loop.tools.session["questions"] and not loop.tools.session["turns"]


def test_schema_and_business_rejections_share_one_repair(scenario):
    loop, queue, modes = scenario
    draft = opening(loop)
    draft["progress"] = {"covered": ["ownership"]}
    queue.extend([reply(body="malformed"), reply(body=json.dumps(draft))])
    with pytest.raises(ModelError, match="progress.covered"):
        decide(loop)
    assert len(modes) == 2
    assert CURRENT_CALL.get()["validation_errors"] == [
        {"path": "progress.covered", "type": "missing_evidence"}
    ]
