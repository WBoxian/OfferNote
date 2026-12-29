"""A per-decision ReAct graph. Only validated output and numeric/enum telemetry leave it."""

from collections.abc import Callable
from dataclasses import dataclass
from functools import cached_property
import json
from operator import add
import re
from time import perf_counter
from typing import Annotated, Literal, TypedDict

from langchain.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import BaseMessage
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langsmith import tracing_context
from pydantic import BaseModel, ValidationError

from .agent_tools import InterviewTools
from .engine import ModelError, RejectedOutput
from .operations import check
from .usage import CURRENT_CALL

MAX_REQUESTS = 4
MAX_ROUNDS = 2


class Outcome(TypedDict):
    result: dict
    model_ms: Annotated[list[int], add]
    nodes: Annotated[list[str], add]
    tool_rounds: int


class State(Outcome):
    messages: Annotated[list[BaseMessage], add]
    correction: str
    repaired: bool


@dataclass
class Task:
    model: BaseChatModel
    system: str
    schema: type[BaseModel]
    reads: InterviewTools | None = None
    verify: Callable[[dict], None] | None = None

    @cached_property
    def tools(self):
        return self.reads.langchain_tools() if self.reads else {}

    def run(self, context: dict) -> Outcome:
        # No persisted prompts, global chat cache, or tracing to an external service.
        with tracing_context(enabled=False, parent=False):
            return GRAPH.invoke(
                {
                    "messages": [
                        SystemMessage(content=self.system),
                        HumanMessage(content=json.dumps(context, ensure_ascii=False)),
                    ],
                    "tool_rounds": 0,
                    "repaired": False,
                },
                context=self,
                config={"recursion_limit": 14},
            )


def reason(state: State, runtime: Runtime[Task]):
    check()
    if len(state["model_ms"]) >= MAX_REQUESTS:
        raise ModelError("超过单轮模型请求预算。已有面试记录保留，未提交本次回答。")
    task = runtime.context
    model = task.model
    if task.tools:
        model = model.bind_tools(
            list(task.tools.values()),
            tool_choice="auto" if state["tool_rounds"] < MAX_ROUNDS else "none",
        )
    start = perf_counter()
    reply = model.invoke(state["messages"])
    elapsed = round((perf_counter() - start) * 1000)
    check()
    return {"messages": [reply], "model_ms": [elapsed], "nodes": ["reason"]}


def route(state: State) -> Literal["act", "validate"]:
    message: AIMessage = state["messages"][-1]
    return "act" if message.tool_calls or message.invalid_tool_calls else "validate"


def act(state: State, runtime: Runtime[Task]):
    """Check call IDs and budget before the first read, then return one observation per call."""
    task = runtime.context
    message: AIMessage = state["messages"][-1]
    pending = message.tool_calls + message.invalid_tool_calls
    if (
        not task.reads
        or state["tool_rounds"] >= MAX_ROUNDS
        or len(pending) + len(task.reads.events) > task.reads.limit
    ):
        raise ModelError("本轮工具调用达到上限，已停止循环。请保留草稿后重试。")
    seen = {m.tool_call_id for m in state["messages"] if isinstance(m, ToolMessage)}
    for call in pending:
        key = call.get("id")
        if not key or not key.strip() or key in seen:
            raise ModelError("工具调用编号缺失或重复，未重复执行。")
        seen.add(key)
    if message.invalid_tool_calls and (
        raw := message.additional_kwargs.get("tool_calls")
    ):
        order = {call["id"]: i for i, call in enumerate(raw)}
        pending.sort(key=lambda call: order[call["id"]])
    observations = []
    for call in pending:
        check()
        observations.append(task.reads.observe(call, task.tools))
        check()
    return {
        "messages": observations,
        "tool_rounds": state["tool_rounds"] + 1,
        "nodes": ["act"],
    }


def validate_output(state: State, runtime: Runtime[Task]):
    check()
    task = runtime.context
    text = state["messages"][-1].content
    hint = ""
    try:
        if not isinstance(text, str) or not text.strip():
            raise ValueError
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
        draft = task.schema.model_validate_json(text).model_dump()
        if task.verify:
            task.verify(draft)
        return {"result": draft, "correction": "", "nodes": ["validate"]}
    except RejectedOutput as exc:
        hint = str(exc)
        errors = [{"path": exc.path, "type": exc.code}]
    except ValidationError as exc:
        errors = [
            {"path": ".".join(map(str, e["loc"])), "type": e["type"]}
            for e in exc.errors(include_input=False, include_url=False)[:8]
        ]
    except ValueError:
        errors = [{"path": "", "type": "empty_output"}]
    usage = CURRENT_CALL.get()
    if usage is not None:
        usage["validation_errors"] = errors
    if state["repaired"]:
        fields = "、".join(e["path"] or "JSON 根对象" for e in errors)
        raise ModelError(
            f"自动修正一次后仍未通过校验（{fields}）。{hint}原有记录已保留，请确认后重试。"
        ) from None
    return {
        "correction": hint + json.dumps(errors, ensure_ascii=False),
        "nodes": ["validate"],
    }


def repair(state: State):
    check()
    usage = CURRENT_CALL.get()
    if usage is not None:
        usage["repairs"] += 1
    prompt = (
        "上次输出未通过校验。请依据原始任务返回完整 JSON 对象，不要 Markdown 或说明文字。"
        "不得猜测证据或修改原始 ID。" + state["correction"]
    )
    return {
        "messages": [HumanMessage(content=prompt)],
        "repaired": True,
        "nodes": ["repair"],
    }


def build_graph():
    graph = StateGraph(State, context_schema=Task, output_schema=Outcome)
    graph.add_node("reason", reason)
    graph.add_node("act", act)
    graph.add_node("validate", validate_output)
    graph.add_node("repair", repair)
    graph.add_edge(START, "reason")
    graph.add_conditional_edges("reason", route)
    graph.add_edge("act", "reason")
    graph.add_conditional_edges(
        "validate", lambda s: "repair" if s["correction"] else END, ["repair", END]
    )
    graph.add_edge("repair", "reason")
    return graph.compile(name="OfferNote")


GRAPH = build_graph()
