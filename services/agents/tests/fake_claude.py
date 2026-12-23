"""A scripted stand-in for the API. No test ever calls the real one."""
from anthropic.types.beta import BetaMessage


def text(value):
    return {"type": "text", "text": value}


def call(name, input, id="toolu_1"):
    return {"type": "tool_use", "id": id, "name": name, "input": input}


def reply(*content, stop="end_turn", container=None, tokens=(100, 50)):
    return BetaMessage.model_validate({
        "id": "msg_1", "type": "message", "role": "assistant", "model": "claude-opus-5-6",
        "content": list(content), "stop_reason": stop, "stop_sequence": None,
        "usage": {"input_tokens": tokens[0], "output_tokens": tokens[1]},
        "container": {"id": container, "expires_at": "2026-12-23T00:00:00Z"} if container else None,
    })


class _Stream:
    def __init__(self, message):
        self.message = message

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get_final_message(self):
        return self.message


class FakeClaude:
    """`script` is a list of replies, or a function from the request to a reply."""

    def __init__(self, script):
        self.script = script if callable(script) else list(script)
        self.requests = []
        self.beta = self
        self.messages = self

    def stream(self, **request):
        request = request | {"messages": list(request["messages"])}
        self.requests.append(request)
        return _Stream(self.script(request) if callable(self.script) else self.script.pop(0))
