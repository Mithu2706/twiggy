"""Which class each kind of language-model failure falls into. No network."""

import httpx
import pytest

from app.agent.errors import ErrorClass, RETRYABLE, classify_llm_error, redact
from app.agent.llm import LLMError

REQUEST = httpx.Request("POST", "http://llm.test/chat/completions")


class FakeProviderError(Exception):
    """Some other client library's exception: it only has a status_code."""

    def __init__(self, status_code: int):
        super().__init__(f"HTTP {status_code}")
        self.status_code = status_code


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (429, ErrorClass.RATE_LIMITED),
        (503, ErrorClass.OVERLOADED),
        (502, ErrorClass.OVERLOADED),
        (504, ErrorClass.OVERLOADED),
        (500, ErrorClass.OVERLOADED),
        (401, ErrorClass.AUTH),
        (403, ErrorClass.AUTH),
        (404, ErrorClass.MODEL_NOT_FOUND),
        (400, ErrorClass.BAD_REQUEST),
        (408, ErrorClass.TIMEOUT),
        (418, ErrorClass.UNKNOWN),
        (200, ErrorClass.UNKNOWN),
    ],
)
def test_a_status_code_maps_to_its_class(status, expected):
    assert classify_llm_error(status) is expected


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (httpx.ReadTimeout("slow"), ErrorClass.TIMEOUT),
        (httpx.ConnectTimeout("slow"), ErrorClass.TIMEOUT),
        (TimeoutError(), ErrorClass.TIMEOUT),
        (LLMError("x", timed_out=True), ErrorClass.TIMEOUT),
        (LLMError("x", status=429), ErrorClass.RATE_LIMITED),
        (LLMError("x", status=503), ErrorClass.OVERLOADED),
        (LLMError("x", status=401), ErrorClass.AUTH),
        (LLMError("x", status=404), ErrorClass.MODEL_NOT_FOUND),
        (LLMError("x", status=400), ErrorClass.BAD_REQUEST),
        (FakeProviderError(429), ErrorClass.RATE_LIMITED),
        (FakeProviderError(403), ErrorClass.AUTH),
        (httpx.HTTPStatusError("x", request=REQUEST, response=httpx.Response(503, request=REQUEST)), ErrorClass.OVERLOADED),
        (LLMError("the reply had no choices"), ErrorClass.UNKNOWN),
        (httpx.ConnectError("no route"), ErrorClass.UNKNOWN),
        (ValueError("anything else"), ErrorClass.UNKNOWN),
        (None, ErrorClass.UNKNOWN),
    ],
)
def test_an_exception_maps_to_its_class(error, expected):
    assert classify_llm_error(error) is expected


def test_an_llm_error_knows_its_own_class():
    assert LLMError("x", status=429).kind is ErrorClass.RATE_LIMITED
    assert LLMError("down").kind is ErrorClass.UNKNOWN  # a bare message is not classifiable


@pytest.mark.parametrize(
    ("status", "message", "expected"),
    [
        (None, "The model is overloaded due to high demand", ErrorClass.OVERLOADED),
        (400, "models/gemini-x was not found for this API version", ErrorClass.MODEL_NOT_FOUND),
        (400, "Model not found", ErrorClass.MODEL_NOT_FOUND),
        (None, "model is no longer available to new users", ErrorClass.MODEL_NOT_FOUND),
        (None, "Quota exceeded for this project", ErrorClass.RATE_LIMITED),
        (400, "API key not valid. Please pass a valid API key.", ErrorClass.AUTH),
        (400, "tool_calls must be followed by tool messages", ErrorClass.BAD_REQUEST),
        (None, "", ErrorClass.UNKNOWN),
    ],
)
def test_the_providers_message_decides_only_when_the_status_does_not(status, message, expected):
    assert classify_llm_error(LLMError("x", status=status, provider_message=message)) is expected


def test_the_status_wins_over_the_text():
    # A 503 whose text mentions a model is still "busy", not "model not found".
    error = LLMError("x", status=503, provider_message="model gemini-x not found in this region")
    assert classify_llm_error(error) is ErrorClass.OVERLOADED


def test_only_busy_slow_and_rate_limited_failures_are_worth_retrying():
    assert RETRYABLE == {ErrorClass.RATE_LIMITED, ErrorClass.OVERLOADED, ErrorClass.TIMEOUT}


# ---------- redaction ----------


def test_redact_removes_the_exact_key_and_key_shaped_strings():
    key = "my-secret-key-value-123456"
    google_shaped = "AI" + "zaSy" + "A1234567890abcdefghijklmn"  # built here so no key-shaped literal sits in the repo
    text = f"bad key {key}; Authorization: Bearer abcdefghijklmnop1234; url ?key={google_shaped}&x=1"

    cleaned = redact(text, key)

    assert key not in cleaned and "abcdefghijklmnop1234" not in cleaned and "AIzaSy" not in cleaned
    assert cleaned.count("[redacted]") == 3
    assert "&x=1" in cleaned  # the rest of the text is left alone


def test_redact_leaves_ordinary_text_and_handles_no_key():
    assert redact("The model is overloaded.", None) == "The model is overloaded."
    assert redact("plain", "") == "plain"
