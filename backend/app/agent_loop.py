"""Bounded model → validated read → observation → decision loop for one interview turn."""

from dataclasses import dataclass, field
import json
from time import perf_counter

from .engine import ModelError
from .operations import check
from .usage import CURRENT_CALL


def tool_spec(name, description, field=None, allowed=()):
    props = {} if field is None else {field: {"type": "string", "enum": list(allowed)}}
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": props,
                "required": list(props),
                "additionalProperties": False,
            },
        },
    }


def specifications(session, recall):
    available = [t["id"] for t in session["topics"] if t["status"] != "closed"]
    specs = [
        tool_spec(
            "read_material_evidence",
            "读取本场指定主题的冻结材料和候选问题。进入新主题前必须调用。",
            "topic_id",
            available,
        ),
        tool_spec(
            "read_scoring_rubric", "读取本场锁定的评分锚点，不向面试者透露答案。"
        ),
    ]
    if recall:
        specs.append(
            tool_spec(
                "read_turn", "按编号回查本主题被节选的原始回答。", "turn_id", recall
            )
        )
    return specs


@dataclass
class Loop:
    client: object
    system: str
    tools: object
    specs: list
    # At most two rounds of tool use plus a final decision. A JSON repair shares this budget.
    requests: int = 0
    rounds: int = 0
    seen: set = field(default_factory=set)
    latency: list = field(default_factory=list)
    messages: list = field(default_factory=list)

    def observation(self, call):
        payload = call.function
        name = payload.name
        spec = next(
            (s["function"] for s in self.specs if s["function"]["name"] == name), None
        )
        try:
            args = json.loads(payload.arguments)
        except (TypeError, ValueError, RecursionError):
            args = None
        if spec is None:
            return self.tools.reject("unknown", "工具不在本轮允许列表内。")
        fields = spec["parameters"]["properties"]
        if (
            not isinstance(args, dict)
            or set(args) != set(fields)
            or any(args[k] not in rule["enum"] for k, rule in fields.items())
        ):
            return self.tools.reject(
                name, "参数错误。只能使用工具定义中列出的必填字段和编号。"
            )
        value = self.tools.invoke(name, args)
        obj = json.loads(value)
        if "error" not in obj and not self.tools.valid_result(name, args, obj):
            raise ModelError("工具回传与当前会话不一致。已中止本次决策，回答尚未提交。")
        return value

    def run(self, prompt):
        messages = self.messages
        if not messages:
            messages.append({"role": "system", "content": self.system})
        messages.append({"role": "user", "content": prompt})
        config = CURRENT_CALL.get()["config"]
        while self.requests < 4:
            check()
            self.requests += 1
            start = perf_counter()
            reply = self.client.chat.completions.create(
                messages=messages,
                model=config["MODEL"],
                max_tokens=int(config["MAX_TOKENS"] or 12000),
                temperature=0.2,
                tools=self.specs,
                tool_choice="auto" if self.rounds < 2 else "none",
            )
            self.latency.append(round((perf_counter() - start) * 1000))
            check()
            choice = reply.choices[0]
            message = choice.message
            pending = message.tool_calls or []
            if not pending:
                if choice.finish_reason != "stop":
                    raise ModelError("模型未给出完整的面试决策，未提交本次回答。")
                # Only a validated final object may advance the session, never a tool result.
                messages.append({"role": "assistant", "content": message.content or ""})
                return message.content
            self.rounds += 1
            if self.rounds > 2 or len(pending) + len(self.tools.events) > 6:
                raise ModelError("本轮工具调用达到上限，已停止循环。请保留草稿后重试。")
            messages.append(
                {
                    "role": "assistant",
                    "content": message.content or "",
                    "tool_calls": [
                        {
                            "type": "function",
                            "id": c.id,
                            "function": {
                                "name": c.function.name,
                                "arguments": c.function.arguments,
                            },
                        }
                        for c in pending
                    ],
                }
            )
            for call in pending:
                check()
                if not call.id or call.id in self.seen:
                    raise ModelError("工具调用编号缺失或重复，未重复执行。")
                self.seen.add(call.id)
                observation = self.observation(call)
                check()
                messages.append(
                    {"role": "tool", "tool_call_id": call.id, "content": observation}
                )
        raise ModelError("超过单轮模型请求预算。已有面试记录保留，未提交本次回答。")
