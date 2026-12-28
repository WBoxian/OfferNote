from types import SimpleNamespace as Obj
import json
import pytest
from pydantic import BaseModel
from app.agent_loop import Loop, specifications
from app.agent_tools import InterviewTools
from app.context_window import compress
from app import context_window
from app.engine import Engine, ModelError
from app.usage import begin_call, end_call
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
            "answer": "我做过指标设计。灰度观察。只有拿到书面许可才能上线。等待复核。",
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
