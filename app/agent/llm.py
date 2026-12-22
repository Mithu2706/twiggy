"""The language model behind the Genie. Replace this file to change provider.

Talks to any OpenAI-compatible /chat/completions endpoint that supports tool calling
(Groq, Gemini's OpenAI-compatible endpoint, ...). The rest of the agent only sees `LLM`.
"""

import logging
import time
from dataclasses import dataclass, field
from typing import Protocol

import httpx

from app import config
from app.agent.errors import ErrorClass, classify_llm_error, redact

logger = logging.getLogger(__name__)

RETRYABLE_STATUS = {429, 500, 502, 503, 504}
RETRY_PAUSES = (2, 5, None)  # seconds to wait after attempt 1 and 2; None = last attempt, give up


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: str  # JSON text, exactly as the model wrote it
    # Provider extras that must go back unchanged with the call. Gemini 3 attaches a
    # "thought signature" here and rejects the next request if it is missing.
    extra_content: dict | None = None


@dataclass
class LLMReply:
    content: str | None = None
    tool_calls: list[ToolCall] = field(default_factory=list)


class LLMError(Exception):
    """The model could not be reached or answered badly. The message is safe to log.

    `status` is the HTTP status if there was an answer, `provider_message` is the provider's
    own text (API key removed), `timed_out` says no answer came in time. `kind` is the class
    the retry policy and the customer-facing message work from.
    """

    def __init__(
        self,
        message: str,
        *,
        status: int | None = None,
        provider_message: str = "",
        timed_out: bool = False,
        retry_after: float | None = None,
    ):
        super().__init__(message)
        self.status = status
        self.provider_message = provider_message
        self.timed_out = timed_out
        self.retry_after = retry_after  # seconds, from a Retry-After header

    @property
    def kind(self) -> ErrorClass:
        return classify_llm_error(self)


class LLM(Protocol):
    def chat(self, messages: list[dict], tools: list[dict]) -> LLMReply: ...


def _retry_after(response: httpx.Response) -> float | None:
    """Seconds from a Retry-After header. A date value is ignored."""
    try:
        return max(0.0, float(response.headers.get("retry-after", "")))
    except ValueError:
        return None


class OpenAICompatibleLLM:
    def __init__(self, base_url: str, api_key: str, model: str, timeout: float = 60.0):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout = timeout

    @classmethod
    def from_env(cls) -> "OpenAICompatibleLLM | None":
        """None if LLM_BASE_URL, LLM_API_KEY or LLM_MODEL is missing."""
        base_url, api_key, model = config.llm_base_url(), config.llm_api_key(), config.llm_model()
        if not (base_url and api_key and model):
            return None
        return cls(base_url, api_key, model)

    def chat(self, messages: list[dict], tools: list[dict]) -> LLMReply:
        body: dict = {"model": self.model, "messages": messages, "temperature": 0.2}
        if tools:
            body["tools"] = tools
        headers = {"Authorization": f"Bearer {self.api_key}"}
        url = f"{self.base_url}/chat/completions"

        for attempt, pause in enumerate(RETRY_PAUSES, start=1):
            try:
                response = httpx.post(url, json=body, headers=headers, timeout=self.timeout)
            except httpx.HTTPError as error:
                raise LLMError(
                    f"Could not reach the language model: {type(error).__name__}",
                    timed_out=isinstance(error, httpx.TimeoutException),
                ) from error
            if response.status_code in RETRYABLE_STATUS and pause is not None:
                logger.info("LLM HTTP %s, retrying (attempt %s)", response.status_code, attempt)
                time.sleep(pause)  # rate limits and "high demand" blips usually pass quickly
                continue
            break

        if response.status_code != 200:
            detail = redact(response.text[:500], self.api_key)
            logger.warning("LLM HTTP %s: %s", response.status_code, detail)
            raise LLMError(
                f"The language model returned HTTP {response.status_code}",
                status=response.status_code,
                provider_message=detail,
                retry_after=_retry_after(response),
            )
        try:
            message = response.json()["choices"][0]["message"]
            calls = [
                ToolCall(
                    id=call.get("id") or f"call_{index}",
                    name=call["function"]["name"],
                    arguments=call["function"].get("arguments") or "{}",
                    extra_content=call.get("extra_content"),
                )
                for index, call in enumerate(message.get("tool_calls") or [])
            ]
        except (KeyError, IndexError, TypeError, ValueError) as error:
            raise LLMError("The language model sent a reply in an unexpected shape") from error
        return LLMReply(content=message.get("content"), tool_calls=calls)
