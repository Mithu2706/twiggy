"""A scripted stand-in for the language model. Tests never touch the network."""

import json
from collections.abc import Callable

from app.agent.llm import LLMReply, ToolCall


def say(text: str) -> LLMReply:
    """The model answers in plain text."""
    return LLMReply(content=text)


def call(name: str, **arguments) -> LLMReply:
    """The model asks for one tool."""
    return LLMReply(tool_calls=[ToolCall(id=f"call_{name}", name=name, arguments=json.dumps(arguments))])


class FakeLLM:
    """Plays back one step per model call. A step is an LLMReply, or a function that gets
    (messages, tools) and returns one, for a model that reacts to what it was shown."""

    def __init__(self, *steps: LLMReply | Callable[[list[dict], list[dict]], LLMReply]):
        self.steps = list(steps)
        self.requests: list[tuple[list[dict], list[dict]]] = []  # (messages, tools) per call

    def chat(self, messages: list[dict], tools: list[dict]) -> LLMReply:
        self.requests.append((messages, tools))
        assert self.steps, "the fake model was asked for more replies than the test scripted"
        step = self.steps.pop(0)
        return step(messages, tools) if callable(step) else step

    @property
    def everything_sent(self) -> str:
        """All text the agent ever sent to the model, for leak checks."""
        return json.dumps(self.requests)
