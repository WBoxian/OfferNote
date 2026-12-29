"""LangChain chat model over the application's metered, cancellable SDK client."""

import json
from typing import Any

from langchain.messages import AIMessage, AIMessageChunk
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import convert_to_openai_messages
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from langchain_core.utils.function_calling import convert_to_openai_tool
from pydantic import Field

from .engine import ModelError


def wire_tool(tool):
    """Keep single-ID enums and exact fields consistent on both provider APIs."""
    spec = convert_to_openai_tool(tool)
    params = spec["function"]["parameters"]
    params["additionalProperties"] = False
    for field in params["properties"].values():
        if "const" in field:
            field["enum"] = [field.pop("const")]
    return spec


def assistant_message(message):
    """Keep wire order and malformed arguments for a matching error observation."""
    raw, valid, invalid = [], [], []
    for call in message.tool_calls or []:
        fn = call.function
        raw.append(
            {
                "id": call.id,
                "type": "function",
                "function": {"name": fn.name, "arguments": fn.arguments},
            }
        )
        try:
            args = json.loads(fn.arguments)
        except (TypeError, ValueError, RecursionError):
            args = None
        if isinstance(args, dict):
            valid.append({"id": call.id, "name": fn.name, "args": args})
        else:
            # Never coerce [], null or other malformed values to an empty argument map.
            invalid.append({"id": call.id, "name": fn.name, "args": fn.arguments})
    return AIMessage(
        content=message.content or "",
        tool_calls=valid,
        invalid_tool_calls=invalid,
        additional_kwargs={"tool_calls": raw} if raw else {},
    )


def wire_messages(messages):
    result = convert_to_openai_messages(messages)
    for msg, data in zip(messages, result, strict=True):
        if isinstance(msg, AIMessage) and "tool_calls" in msg.additional_kwargs:
            # LangChain's default converter drops invalid calls, leaving dangling tool IDs.
            data["tool_calls"] = msg.additional_kwargs["tool_calls"]
    return result


class OfferChat(BaseChatModel):
    """One client per business call, shared only across its own tool and repair steps."""

    client: Any = Field(exclude=True, repr=False)
    model: str
    max_tokens: int = 12000
    cache: bool = False

    @property
    def _llm_type(self):
        return "offernote"

    def bind_tools(self, tools, *, tool_choice="auto", **kwargs):
        return self.bind(
            tools=[wire_tool(t) for t in tools],
            tool_choice=tool_choice,
            **kwargs,
        )

    def _request(self, messages, **kwargs):
        return self.client.chat.completions.create(
            model=self.model,
            messages=wire_messages(messages),
            max_tokens=self.max_tokens,
            temperature=0.2,
            **kwargs,
        )

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        if stop:
            kwargs["stop"] = stop
        choice = self._request(messages, **kwargs).choices[0]
        message = assistant_message(choice.message)
        pending = message.tool_calls or message.invalid_tool_calls
        if (pending and not kwargs.get("tools")) or choice.finish_reason != (
            "tool_calls" if pending else "stop"
        ):
            raise ModelError("模型未完整返回工具调用或最终结果，本次操作未提交。")
        return ChatResult(generations=[ChatGeneration(message=message)])

    def _stream(self, messages, stop=None, run_manager=None, **kwargs):
        if stop:
            kwargs["stop"] = stop
        stream = self._request(
            messages, stream=True, stream_options={"include_usage": True}, **kwargs
        )
        try:
            for chunk in stream:
                if chunk.choices and (text := chunk.choices[0].delta.content):
                    yield ChatGenerationChunk(message=AIMessageChunk(content=text))
        finally:
            stream.close()
