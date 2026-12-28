"""Stateless Responses transport with HelloAgents tool and usage compatibility."""

from types import SimpleNamespace as Obj


def usage(response):
    u = response.usage
    if not u:
        return None
    return Obj(
        prompt_tokens=u.input_tokens,
        completion_tokens=u.output_tokens,
        total_tokens=u.total_tokens,
        prompt_tokens_details=u.input_tokens_details,
    )


def stream_chunks(source):
    try:
        for event in source:
            if event.type == "response.output_text.delta":
                yield Obj(
                    usage=None,
                    choices=[Obj(delta=Obj(content=event.delta), finish_reason=None)],
                )
            if event.type in ("response.completed", "response.incomplete"):
                yield Obj(
                    usage=usage(event.response),
                    choices=[
                        Obj(
                            delta=Obj(content=""),
                            finish_reason="stop"
                            if event.type == "response.completed"
                            else "length",
                        )
                    ],
                )
    finally:
        source.close()


def adapt(client):
    """Each client belongs to one business call. No cross-session prompt cache."""
    history = []

    def create(
        *,
        messages,
        model,
        max_tokens,
        tools=None,
        tool_choice="auto",
        stream=False,
        **_,
    ):
        if messages[-1]["role"] == "user":
            if history:
                # Carry the original schema, tool responses and failed output into a single repair.
                history.append(messages[-1])
            else:
                history[:] = messages
        else:
            last = max(i for i, m in enumerate(messages) if m["role"] == "assistant")
            for m in messages[last + 1 :]:
                history.append(
                    {
                        "type": "function_call_output",
                        "call_id": m["tool_call_id"],
                        "output": m["content"],
                    }
                )
        options = {}
        if tools:
            options.update(
                tools=[
                    {"type": "function", **t["function"], "strict": False}
                    for t in tools
                ],
                tool_choice=tool_choice,
                include=["reasoning.encrypted_content"],
            )
        response = client.responses.create(
            model=model,
            input=history.copy(),
            store=False,
            stream=stream,
            max_output_tokens=max_tokens,
            reasoning={"effort": "low"},
            **options,
        )
        if stream:
            return stream_chunks(response)
        history.extend(response.output)
        calls = [
            Obj(
                id=t.call_id,
                type="function",
                function=Obj(name=t.name, arguments=t.arguments),
            )
            for t in response.output
            if t.type == "function_call"
        ]
        reason = "tool_calls" if calls else "stop"
        message = Obj(content=response.output_text, tool_calls=calls)
        return Obj(
            usage=usage(response),
            choices=[
                Obj(
                    message=message,
                    finish_reason=reason
                    if response.status == "completed"
                    else "length",
                )
            ],
        )

    client.chat.completions.create = create
