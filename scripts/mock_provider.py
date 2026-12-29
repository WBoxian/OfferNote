"""仅供本地协议测试的确定性模型服务，不能用于能力或效果评测。"""

import json
import sys
from http.server import BaseHTTPRequestHandler
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))


def response_for(body, *, analysis=None, repair_opening=False):
    from app import demo
    from app.rubric import RUBRIC

    messages = body["messages"]
    user = next(m["content"] for m in messages if m["role"] == "user")
    if body.get("tools"):
        names = {t["function"]["name"] for t in body["tools"]}
        if "get_probe_nonce" in names:
            if messages[-1]["role"] == "tool":
                return {"role": "assistant", "content": messages[-1]["content"]}
            return {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "probe-call",
                        "type": "function",
                        "function": {
                            "name": "get_probe_nonce",
                            "arguments": '{"input":"check"}',
                        },
                    }
                ],
            }
        context = json.loads(user)
        topics = context["topics"]
        current = next(
            (t for t in topics if t["id"] == context["current_topic_id"]), None
        )
        available = [t for t in topics if t["status"] == "unvisited"]
        count = context["current_topic_turns"]
        action = (
            "ask_followup"
            if current and count < 3 and "ask_followup" in context["allowed_targets"]
            else "switch_topic"
            if available
            else "finish"
        )
        target = available[0] if action == "switch_topic" else current
        if (
            not any(m["role"] == "tool" for m in messages)
            and body.get("tool_choice") != "none"
        ):
            calls = [
                {
                    "id": "material-call",
                    "type": "function",
                    "function": {
                        "name": "read_material_evidence",
                        "arguments": json.dumps({"topic_id": target["id"]}),
                    },
                }
            ]
            assert "read_topic_history" not in names
            return {"role": "assistant", "content": None, "tool_calls": calls}
        material = next(
            json.loads(m["content"])
            for m in messages
            if m["role"] == "tool" and m.get("tool_call_id") == "material-call"
        )
        if repair_opening and not current and messages[-1]["role"] == "tool":
            # Force exactly one correction after a successful read, including on Responses.
            return {"role": "assistant", "content": "malformed"}
        progress = {"covered": [], "gaps": [], "contradictions": [], "evidence": []}
        if context["latest_turn"]:
            turn = context["latest_turn"]
            progress.update(
                covered=["ownership"],
                evidence=[{"turn_id": turn["turn_id"], "quote": turn["answer"][:40]}],
            )
        question = (
            None
            if action == "finish"
            else {
                "text": f"请围绕{target['title']}说明第{count if action == 'ask_followup' else 0}层实现，具体是怎样完成和验证的？",
                "topic": target["title"],
                "source_quote": material["claims"][0]["quote"],
                "intent": "核对具体实现。",
                "criteria": ["实际个人动作", "可核验实现"],
            }
        )
        decision = {
            "action": action,
            "topic_id": target["id"],
            "reason": "根据本轮回答继续核实或切换主题。",
            "closure": None
            if not current or action == "ask_followup"
            else "sufficient",
            "question": question,
            "progress": progress,
        }
        return {
            "role": "assistant",
            "content": json.dumps(decision, ensure_ascii=False),
        }
    context = json.loads(user)
    if "answer" in context and "question" in context:
        output = {
            "score": 2,
            "quote": context["answer"][:20],
            "reason": "模拟单轮评审",
            "next_practice": "提供验证记录",
        }
    elif "resume" in context and "rubric" not in context:
        output = analysis or demo.analyze(context["resume"], context["job"])
    elif "rubric" not in context and "turns" in context:
        output = {
            "answers": [
                {
                    "turn_id": t["turn_id"],
                    "answer": "学习示范：先明确输入输出和个人负责的边界，再说明接口实现、失败场景与测试断言。具体结果应结合真实项目补充。",
                    "key_points": ["实现步骤", "失败验证"],
                    "pitfalls": ["避免编造项目指标"],
                }
                for t in context["turns"]
            ]
        }
    else:
        assert "trace" not in context and all(
            set(t) == {"id", "title"} for t in context["topics"]
        )
        first = context["turns"][0]
        ref = {"turn_id": first["turn_id"], "quote": first["answer"][:40]}
        output = {
            "summary": "模拟服务返回的协议测试评审，不代表实际模型效果。",
            "scores": [
                {
                    "dimension": d["id"],
                    "score": 3,
                    "reason": "仅用于测试带证据评分协议。",
                    "evidence": [ref],
                }
                for d in RUBRIC["dimensions"]
            ],
            "topics": [],
            "strengths": [{"text": "模拟的证据引用观察。", "evidence": [ref]}],
            "weaknesses": [{"text": "模拟的待完善观察。", "evidence": [ref]}],
            "improvements": [
                {
                    "topic_id": first["question"]["topic_id"],
                    "priority": "high",
                    "title": "补充验证材料",
                    "detail": "模拟服务行动项。",
                    "exercise": "准备实际断言和运行记录。",
                    "evidence": [ref],
                }
            ],
        }
        for topic in context["topics"]:
            turn = next(
                t for t in context["turns"] if t["question"]["topic_id"] == topic["id"]
            )
            output["topics"].append(
                {
                    "topic_id": topic["id"],
                    "score": 2,
                    "reason": "模拟服务主题评分。",
                    "evidence": [
                        {"turn_id": turn["turn_id"], "quote": turn["answer"][:40]}
                    ],
                }
            )
    return {"role": "assistant", "content": json.dumps(output, ensure_ascii=False)}


def responses_request(body):
    """Check stateless continuation and translate the synthetic request for response_for."""
    assert body["store"] is False and body["reasoning"] == {"effort": "low"}
    assert not body["stream"] and "previous_response_id" not in body
    messages = []
    pending = set()
    for item in body["input"]:
        kind = item.get("type")
        if kind == "reasoning":
            assert item["encrypted_content"] == "local-only"
        elif kind == "function_call":
            assert body["include"] == ["reasoning.encrypted_content"]
            assert any(m.get("type") == "reasoning" for m in body["input"])
            pending.add(item["call_id"])
        elif kind == "function_call_output":
            pending.remove(item["call_id"])
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": item["call_id"],
                    "content": item["output"],
                }
            )
        elif item.get("role") == "assistant":
            messages.append(
                {"role": "assistant", "content": item["content"][0]["text"]}
            )
        else:
            messages.append(item)
    assert not pending
    return {
        "messages": messages,
        "tools": [{"function": t} for t in body.get("tools", [])],
        "tool_choice": body.get("tool_choice"),
    }


def responses_result(message, model):
    if calls := message.get("tool_calls"):
        output = [
            {
                "type": "reasoning",
                "id": "rs_1",
                "summary": [],
                "encrypted_content": "local-only",
            },
            *[
                {
                    "type": "function_call",
                    "id": "fc_" + call["id"],
                    "call_id": call["id"],
                    **call["function"],
                }
                for call in calls
            ],
        ]
    else:
        output = [
            {
                "type": "message",
                "id": "msg_test",
                "role": "assistant",
                "status": "completed",
                "content": [
                    {
                        "type": "output_text",
                        "text": message["content"],
                        "annotations": [],
                    }
                ],
            }
        ]
    return {
        "id": "resp_local",
        "object": "response",
        "created_at": 0,
        "model": model,
        "status": "completed",
        "output": output,
        "usage": {
            "input_tokens": 10,
            "output_tokens": 10,
            "total_tokens": 20,
            "input_tokens_details": {"cached_tokens": 0},
        },
    }


class Handler(BaseHTTPRequestHandler):
    requests = []
    suppress_tools = False

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        responses = self.path == "/v1/responses"
        assert self.path in {"/v1/chat/completions", "/v1/responses"}
        assert responses == (body["model"] == "gpt-6-luna")
        model = body["model"]
        if responses:
            body = responses_request(body)
        self.requests.append(body)
        message = (
            {"role": "assistant", "content": "{}"}
            if self.suppress_tools and body.get("tools")
            else response_for(body, repair_opening=True)
        )
        result = (
            responses_result(message, model)
            if responses
            else {
                "id": "local-test",
                "object": "chat.completion",
                "created": 0,
                "model": "local-check",
                "choices": [
                    {
                        "index": 0,
                        "message": message,
                        "finish_reason": "tool_calls"
                        if message.get("tool_calls")
                        else "stop",
                    }
                ],
                "usage": {
                    "prompt_tokens": 10,
                    "completion_tokens": 10,
                    "total_tokens": 20,
                },
            }
        )
        encoded = json.dumps(result).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def log_message(self, *_args):
        pass


def verify():
    import tempfile
    from fastapi.testclient import TestClient
    from app.main import create_app

    Handler.requests.clear()
    with tempfile.TemporaryDirectory(prefix="offernote-native-") as directory:
        with TestClient(create_app(str(Path(directory) / "test.sqlite3"))) as client:

            def request(method, path, **kwargs):
                response = client.request(method, path, **kwargs)
                assert response.is_success, response.text
                return response.json()

            assert request("POST", "/api/model-check")["supported"]
            workspace = request("POST", "/api/workspaces/demo")
            base = f"/api/workspaces/{workspace['id']}"
            request("POST", base + "/analyze", json={"mode": "live"})
            workspace = request(
                "POST", base + "/sessions", json={"mode": "live", "count": 4}
            )
            session = workspace["sessions"][-1]
            assert len(session["questions"]) == 1
            assert session["prompt_version"] == "interview-v4.0"
            assert session["trace"][0]["loop"]["nodes"] == [
                "reason",
                "act",
                "reason",
                "validate",
                "repair",
                "reason",
                "validate",
            ]
            for index in range(4):
                request(
                    "POST",
                    base + f"/sessions/{session['id']}/answers",
                    json={
                        "question_id": session["questions"][-1]["id"],
                        "request_id": f"native-answer-{index}",
                        "answer": "我负责接口与测试，用 pytest 核验空字段不推进状态。尚未提供独立效果评测记录。",
                    },
                )
                session = request("GET", base)["sessions"][-1]
            assert session["status"] == "completed"
            assert (
                session["report"]["total_score"] == 75
                and session["report"]["covered_weight"] == 100
            )
            assert len(session["report"]["reference_answers"]) == 4
            assert len(session["assessments"]) == 4 and all(
                a["status"] == "verified" for a in session["assessments"].values()
            )
            events = request("GET", base + "/events")
            assert all(
                e["tokens"] > 0 and e["usage_complete"]
                for e in events
                if e["stage"] != "tool"
            )
            assert any(e["stage"] == "reference_answers" for e in events)
            assert session["questions"][2]["follow_up_depth"] == 2
            assert (
                session["questions"][3]["topic_id"]
                != session["questions"][0]["topic_id"]
            )
            assert all(entry["tools"] for entry in session["trace"][:-1])
            assert any(
                m["role"] == "tool"
                for body in Handler.requests
                for m in body["messages"]
            )
            corrections = [
                body["messages"]
                for body in Handler.requests
                if sum(m["role"] == "user" for m in body["messages"]) > 1
            ]
            assert len(corrections) == 1
            assert corrections[0][-2]["content"] == "malformed"
            assert "上次输出未通过校验" in corrections[0][-1]["content"]
            assert any(m["role"] == "tool" for m in corrections[0])
            assert sum(e.get("repairs", 0) for e in events) == 1
            Handler.suppress_tools = True
            try:
                assert client.post("/api/model-check").status_code == 502
                before = request("GET", base)
                assert (
                    client.post(
                        base + "/sessions", json={"mode": "live", "count": 4}
                    ).status_code
                    == 502
                )
                assert request("GET", base)["revision"] == before["revision"]
            finally:
                Handler.suppress_tools = False
            print(
                "PASS: LangChain / LangGraph ReAct, three rounds in one topic, topic switch, independent judge and weighted score."
            )
