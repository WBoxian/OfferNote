from types import SimpleNamespace as Obj
import json
import pytest
from pydantic import BaseModel
from app.agent_loop import Task
from app.chat_model import OfferChat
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
    requests = []

    def create(**kwargs):
        requests.append(kwargs)
        return queue.pop(0)

    client = Obj(chat=Obj(completions=Obj(create=create)))
    tool_id = "older"
    tools.recall[tool_id] = {"turn_id": tool_id, "answer": "旧原文"}
    loop = Task(OfferChat(model="test", client=client), "严格检查", Reply, tools)
    state, token = begin_call({"MODEL": "test", "MAX_TOKENS": "240"})
    try:
        yield loop, queue, requests
    finally:
        end_call(state, token)


def test_loop_repair_and_native_calls_keep_context(scenario):
    loop, queue, requests = scenario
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
    out = loop.run({"goal": "ask one"})
    assert out["result"]["selected"] == "t"
    assert out["nodes"] == [
        "reason",
        "act",
        "reason",
        "act",
        "reason",
        "validate",
        "repair",
        "reason",
        "validate",
    ]
    assert out["tool_rounds"] == 2
    assert len(out["model_ms"]) == 4 and "messages" not in out
    assert [r["tool_choice"] for r in requests] == ["auto", "auto", "none", "none"]
    assert [r["status"] for r in loop.reads.events] == ["error", "success", "success"]
    assert json.loads(requests[-1]["messages"][1]["content"])["goal"] == "ask one"
    assert "旧原文" in next(
        m["content"]
        for m in requests[-1]["messages"]
        if m.get("tool_call_id") == "history"
    )
    assert "旧原文" not in str(loop.reads.events)
    specs = {
        s["function"]["name"]: s["function"]["parameters"] for s in requests[0]["tools"]
    }
    assert specs["read_material_evidence"]["properties"]["topic_id"]["enum"] == ["t"]
    assert specs["read_turn"]["properties"]["turn_id"]["enum"] == ["older"]
    assert all(not schema["additionalProperties"] for schema in specs.values())
    assert "read_topic_history" not in specs


def test_malformed_and_valid_calls_return_observations_in_wire_order(scenario):
    loop, queue, requests = scenario
    queue.extend(
        [
            reply(
                call("read_scoring_rubric", "[]", "err"),
                call("read_scoring_rubric", "{}", "ok"),
            ),
            reply(body='{"selected":"t"}'),
        ]
    )
    loop.run({})
    bad, good = requests[-1]["messages"][-2:]
    assert bad["tool_call_id"] == "err" and "error" in json.loads(bad["content"])
    assert (
        good["tool_call_id"] == "ok"
        and json.loads(good["content"]) == loop.reads.session["rubric"]
    )


@pytest.mark.parametrize("key", [None, "", "  ", "used"])
def test_missing_or_reused_call_id_prevents_the_entire_next_batch(scenario, key):
    loop, queue, _ = scenario
    queue.extend(
        [
            reply(call("read_scoring_rubric", "{}", "used")),
            reply(
                call("read_scoring_rubric", "{}", "fresh"),
                call("read_scoring_rubric", "{}", key),
            ),
        ]
    )
    with pytest.raises(ModelError, match="编号缺失或重复"):
        loop.run({})
    assert len(loop.reads.events) == 1


def test_runtime_history_counts_against_the_same_budget(scenario):
    loop, queue, _ = scenario
    loop.reads.session.update(current_topic_id="t", turns=[])
    loop.reads.invoke("read_topic_history", {"topic_id": "t"}, origin="runtime")
    queue.append(reply(*(call("read_scoring_rubric", "{}", str(i)) for i in range(6))))
    with pytest.raises(ModelError, match="工具调用达到上限"):
        loop.run({})
    assert [e["origin"] for e in loop.reads.events] == ["runtime"]


def test_cancel_during_read_stops_before_next_tool_or_model(scenario, monkeypatch):
    from app.operations import Jobs, Stopped

    loop, queue, requests = scenario
    jobs = Jobs()
    original = loop.reads.invoke

    def cancel_after_read(name, params):
        result = original(name, params)
        assert jobs.cancel("workspace", "submission")
        return result

    monkeypatch.setattr(loop.reads, "invoke", cancel_after_read)
    queue.append(
        reply(
            call("read_scoring_rubric", "{}", "one"),
            call("read_scoring_rubric", "{}", "two"),
        )
    )
    with jobs.track("workspace", "submission"), pytest.raises(Stopped):
        loop.run({})
    assert len(requests) == len(loop.reads.events) == 1


def test_parallel_graph_runs_isolate_observations_and_disable_external_tracing():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from langsmith import tracing_context
    from langsmith.utils import tracing_is_enabled

    barrier = Barrier(2)

    def run(key):
        tools = InterviewTools(Engine(None), {"topics": [], "rubric": {"score": key}})

        def create(**kwargs):
            assert tracing_is_enabled() is False
            message = kwargs["messages"][-1]
            if message["role"] == "user":
                barrier.wait(timeout=5)
                return reply(call("read_scoring_rubric", "{}", "same-id"))
            assert json.loads(message["content"]) == {"score": key}
            return reply(body=json.dumps({"selected": key}))

        client = Obj(chat=Obj(completions=Obj(create=create)))
        with tracing_context(enabled="local"):
            model = OfferChat(model="test", client=client)
            outcome = Task(model, "test", Reply, tools).run({})
            assert tracing_is_enabled() == "local"
        assert len(tools.events) == 1
        return outcome["result"]["selected"]

    with ThreadPoolExecutor(2) as pool:
        assert list(pool.map(run, ["first", "second"])) == ["first", "second"]


@pytest.mark.parametrize(
    "name,args",
    [
        ("read_turn", '{"turn_id":"other"}'),
        ("read_scoring_rubric", "not-json"),
        ("read_scoring_rubric", "null"),
        ("read_scoring_rubric", "[]"),
        ("read_scoring_rubric", '{"extra": "forbidden"}'),
        ("read_topic_history", '{"topic_id":"t"}'),
        ("read_material_evidence", '{"topic_id":"t","path":"extra"}'),
        ("other", "{}"),
    ],
)
def test_bad_calls_return_observation_without_read(scenario, name, args, monkeypatch):
    loop, queue, requests = scenario
    monkeypatch.setattr(
        loop.reads, "invoke", lambda *a: pytest.fail("should not invoke")
    )
    queue.extend([reply(call(name, args)), reply(body='{"selected":"t"}')])
    loop.run({})
    messages = requests[-1]["messages"]
    assert messages[-2]["tool_calls"][0]["function"]["arguments"] == args
    assert messages[-1]["tool_call_id"] == "fn1"
    assert "error" in json.loads(messages[-1]["content"])
    assert [e["status"] for e in loop.reads.events] == ["error"]


@pytest.mark.parametrize("fault", ["duplicate", "limit", "inconsistent", "overflow"])
def test_fail_closed(scenario, monkeypatch, fault):
    loop, queue, requests = scenario

    def tool(n):
        return call("read_material_evidence", '{"topic_id":"t"}', str(n))

    if fault == "duplicate":
        queue.extend([reply(tool(1), tool(1))])
    elif fault == "limit":
        queue.extend([reply(tool(i)) for i in range(3)])
    elif fault == "overflow":
        queue.append(reply(*(tool(i) for i in range(7))))
    else:
        monkeypatch.setattr(loop.reads, "invoke", lambda *_: '{"topic_id":"other"}')
        queue.append(reply(tool(0)))
    with pytest.raises(ModelError):
        loop.run({"task": "test"})
    if fault in {"duplicate", "overflow"}:
        assert not loop.reads.events
    assert len(requests) <= 3 and len(loop.reads.events) <= 2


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
                        "nodes": ["reason", private, "validate"],
                    },
                    "tools": [
                        {"name": "read_turn", "args": private, "output": private}
                    ],
                }
            ],
        }
    )
    assert private not in json.dumps(record)
    assert record["steps"][0]["loop"] == {
        "prior_chars": 44,
        "model_ms": [14],
        "nodes": ["reason", "validate"],
    }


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
    loop.reads.session.update(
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
    loop.schema = InterviewDecision
    loop.verify = lambda raw: validate(loop.reads.session, raw, loop.reads.events)
    return loop.run({})["result"]


def test_missing_read_can_use_remaining_tool_budget_during_repair(scenario):
    loop, queue, requests = scenario
    draft = json.dumps(opening(loop))
    queue.extend(
        [
            reply(body=draft),
            reply(call("read_material_evidence", '{"topic_id":"t"}')),
            reply(body=draft),
        ]
    )
    assert decide(loop)["topic_id"] == "t"
    assert [r["tool_choice"] for r in requests] == ["auto"] * 3 and len(
        loop.reads.events
    ) == 1
    assert "missing_read" in requests[-1]["messages"][3]["content"]
    assert CURRENT_CALL.get()["repairs"] == 1


def test_second_bad_transition_stops_without_persisting_candidate_text(scenario):
    loop, queue, requests = scenario
    draft = opening(loop)
    draft["question"]["source_quote"] = "绝对不应被记入日志的模型内容"
    queue.extend([reply(body=json.dumps(draft))] * 2)
    with pytest.raises(ModelError, match=r"question\.source_quote") as exc:
        decide(loop)
    state = CURRENT_CALL.get()
    assert len(requests) == 2 and state["repairs"] == 1
    assert state["validation_errors"] == [
        {"path": "question.source_quote", "type": "unverified_quote"}
    ]
    assert draft["question"]["source_quote"] not in str(exc.value)
    assert not loop.reads.session["questions"] and not loop.reads.session["turns"]


def test_schema_and_business_rejections_share_one_repair(scenario):
    loop, queue, requests = scenario
    draft = opening(loop)
    draft["progress"] = {"covered": ["ownership"]}
    queue.extend([reply(body="malformed"), reply(body=json.dumps(draft))])
    with pytest.raises(ModelError, match="progress.covered"):
        decide(loop)
    assert len(requests) == 2
    assert CURRENT_CALL.get()["validation_errors"] == [
        {"path": "progress.covered", "type": "missing_evidence"}
    ]
