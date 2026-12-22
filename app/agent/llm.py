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
from app.agent.errors import RETRYABLE, ErrorClass, classify_llm_error, redact

logger = logging.getLogger(__name__)

RETRY_DELAYS = (1, 2, 4)  # seconds before retry 1, 2 and 3: at most 3 retries, 4 attempts in all
MAX_RETRY_AFTER = 10  # never wait longer than this for a provider's Retry-After header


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
    """One HTTP request per `chat` call. Waiting and retrying is `RetryingLLM`'s job."""

    def __init__(self, base_url: str, api_key: str, model: str, timeout: float | None = None):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout = timeout if timeout is not None else config.llm_timeout()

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

        try:
            response = httpx.post(url, json=body, headers=headers, timeout=self.timeout)
        except httpx.HTTPError as error:
            raise LLMError(
                f"Could not reach the language model: {type(error).__name__}",
                timed_out=isinstance(error, httpx.TimeoutException),
            ) from error

        if response.status_code != 200:
            detail = redact(response.text[:500], self.api_key)
            logger.warning("LLM model=%s HTTP %s: %s", self.model, response.status_code, detail)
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


class RetryingLLM:
    """Asks again when a failure is the kind that passes: rate limits, a busy provider, a stall.

    A wrong key, a retired model or a rejected request fails at once, because waiting cannot
    fix it. Asking the model again is safe: the call only reads, and tools run afterwards.
    `delays` and `sleep` can be replaced so tests do not wait.
    """

    def __init__(self, inner: LLM, delays: tuple[float, ...] = RETRY_DELAYS, sleep=None):
        self.inner = inner
        self.delays = delays
        self.sleep = sleep if sleep is not None else time.sleep

    def chat(self, messages: list[dict], tools: list[dict]) -> LLMReply:
        for retries_done, delay in enumerate((*self.delays, None)):
            try:
                return self.inner.chat(messages, tools)
            except LLMError as error:
                if error.kind not in RETRYABLE or delay is None:
                    raise  # not worth retrying, or out of retries
                wait = self._wait(delay, error)
                logger.info(
                    "LLM %s (HTTP %s), retry %s of %s in %.1fs",
                    error.kind.value, error.status or "none", retries_done + 1, len(self.delays), wait,
                )
                self.sleep(wait)
        raise AssertionError("unreachable")  # the loop either returns or raises

    @staticmethod
    def _wait(delay: float, error: LLMError) -> float:
        """The backoff delay, or the provider's Retry-After (up to 10 s) if that is longer."""
        if error.retry_after:
            return max(delay, min(error.retry_after, MAX_RETRY_AFTER))
        return delay


class FallbackLLM:
    """Tries other models when the main one is still overloaded after its retries.

    Only OVERLOADED triggers it. A rejected key, a retired model name or a rate limit would fail
    the same way on another model, and the customer should hear the real reason. Each fallback
    gets one attempt. If none answers, the main model's error is raised, because that is the
    real problem; what the fallbacks said is logged.
    """

    def __init__(self, primary: LLM, fallbacks: list[tuple[str, LLM]], primary_name: str = "the main model"):
        self.primary = primary
        self.fallbacks = fallbacks
        self.primary_name = primary_name

    def chat(self, messages: list[dict], tools: list[dict]) -> LLMReply:
        try:
            return self.primary.chat(messages, tools)
        except LLMError as error:
            if error.kind is not ErrorClass.OVERLOADED:
                raise
            for name, model in self.fallbacks:
                try:
                    reply = model.chat(messages, tools)
                except LLMError as fallback_error:
                    logger.warning(
                        "LLM fallback model=%s also failed: class=%s status=%s",
                        name, fallback_error.kind.value, fallback_error.status or "none",
                    )
                    continue
                logger.info("LLM answered by fallback model=%s because %s stayed overloaded", name, self.primary_name)
                return reply
            raise error


def build_llm() -> LLM | None:
    """The model the app uses, from the environment: None if it is not configured."""
    adapter = OpenAICompatibleLLM.from_env()
    if adapter is None:
        return None
    llm: LLM = RetryingLLM(adapter)
    fallbacks = [
        (name, OpenAICompatibleLLM(adapter.base_url, adapter.api_key, name, adapter.timeout))
        for name in config.llm_fallback_models()
    ]
    return FallbackLLM(llm, fallbacks, primary_name=adapter.model) if fallbacks else llm
