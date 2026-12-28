"""按一次业务调用归集普通响应和流式响应的最终用量，不保存提示词或回答正文。"""

from contextvars import ContextVar
from .pricing import standard_estimate
from .operations import attach, check

CURRENT_CALL = ContextVar("offernote_model_call", default=None)


def reported_usage(usage):
    fields = ("prompt_tokens", "completion_tokens", "total_tokens")
    values = tuple(getattr(usage, field, None) for field in fields)
    if not all(type(value) is int and value >= 0 for value in values):
        return None
    details = getattr(usage, "prompt_tokens_details", None)
    cached = getattr(details, "cached_tokens", None)
    if type(cached) is not int or not 0 <= cached <= values[0]:
        cached = None
    written = getattr(details, "cache_write_tokens", 0)
    if type(written) is not int or not 0 <= written <= values[0] - (cached or 0):
        written = None
    return (*values, cached, written)


def replace_usage(state, sample, previous=None):
    if previous is None:
        state["reported"] += 1
    names = (
        "input_tokens",
        "output_tokens",
        "tokens",
        "cached_input_tokens",
        "cache_write_tokens",
    )
    for name, value, old in zip(names, sample, previous or (0,) * len(names)):
        state[name] += (value or 0) - (old or 0)
    state["cache_reports"] += int(None not in sample[3:]) - int(
        previous is not None and None not in previous[3:]
    )


def instrument(llm):
    create = llm._client.chat.completions.create
    state = CURRENT_CALL.get()
    if state is not None:
        state["clients"].append(llm._client)
    attach(llm._client)

    def tracked(**kwargs):
        check()
        if state is not None:
            state["requests"] += 1
        try:
            response = create(**kwargs)
        except Exception:
            check()
            raise
        if kwargs.get("stream"):
            return tracked_stream(response, state)
        if state is not None:
            state["responses"] += 1
            sample = reported_usage(response.usage)
            if sample:
                replace_usage(state, sample)
            state["finish_reason"] = response.choices[0].finish_reason
        choice = response.choices[0]
        check()
        if choice.finish_reason == "length":
            from .engine import ModelError

            raise ModelError(
                "模型输出达到 Token 上限，结果被截断；请在模型设置中提高最大输出 Token，或减少本场面试轮数后重试。"
            )
        return response

    llm._client.chat.completions.create = tracked
    return llm


def begin_call(config):
    state = {
        "config": config,
        "clients": [],
        "requests": 0,
        "responses": 0,
        "reported": 0,
        "input_tokens": 0,
        "cached_input_tokens": 0,
        "cache_write_tokens": 0,
        "cache_reports": 0,
        "output_tokens": 0,
        "tokens": 0,
        "finish_reason": None,
        "repairs": 0,
        "validation_errors": [],
    }
    return state, CURRENT_CALL.set(state)


def public_usage(state):
    complete = (
        state["requests"] > 0
        and state["reported"] == state["requests"]
        and not state.get("stream_incomplete", False)
    )
    cached = (
        state["cached_input_tokens"]
        if complete and state["cache_reports"] == state["requests"]
        else None
    )
    return {
        "tokens": state["tokens"] if state["reported"] else None,
        "input_tokens": state["input_tokens"] if state["reported"] else None,
        "output_tokens": state["output_tokens"] if state["reported"] else None,
        "usage_complete": complete,
        "cached_input_tokens": cached,
        "cache_write_tokens": state["cache_write_tokens"]
        if cached is not None
        else None,
        "estimated_usd": standard_estimate(
            state["config"],
            state["input_tokens"],
            cached,
            state["output_tokens"],
            state["cache_write_tokens"],
        ),
        "model_requests": state["requests"],
        "finish_reason": state["finish_reason"],
        "repairs": state["repairs"],
        "validation_errors": state["validation_errors"],
    }


def end_call(state, token):
    try:
        for client in state["clients"]:
            client.close()
    finally:
        CURRENT_CALL.reset(token)


def tracked_stream(response, state):
    """同一流中的 usage 是累计快照，只计最后一次；不计推理正文。"""
    snapshot = None
    finish_reason = None
    final_usage = False
    if state is not None:
        state["stream_incomplete"] = True
    try:
        for chunk in response:
            check()
            usage = getattr(chunk, "usage", None)
            if state is not None and usage is not None:
                values = reported_usage(usage)
                if values:
                    replace_usage(state, values, snapshot)
                    snapshot = values
                    final_usage = bool(
                        finish_reason
                        or (chunk.choices and chunk.choices[0].finish_reason)
                    )
            if chunk.choices and chunk.choices[0].finish_reason:
                finish_reason = chunk.choices[0].finish_reason
                if state is not None:
                    state["finish_reason"] = finish_reason
            yield chunk
        if state is not None:
            state["responses"] += 1
            state["stream_incomplete"] = not final_usage
        if finish_reason == "length":
            from .engine import ModelError

            raise ModelError(
                "模型输出达到 Token 上限，流式回答未保存；请提高输出预算后重试。"
            )
    except Exception:
        check()
        raise
    finally:
        response.close()
