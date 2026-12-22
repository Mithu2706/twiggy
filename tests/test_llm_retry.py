"""The retry policy: ask again only when waiting can help. Delays are injected, so nothing waits."""

import httpx
import pytest

from app.agent import llm as llm_module
from app.agent.errors import ErrorClass
from app.agent.llm import LLMError, LLMReply, OpenAICompatibleLLM, RetryingLLM, build_llm

OK = LLMReply(content="ok")


class Scripted:
    """A model that fails or answers as scripted, one step per call."""

    def __init__(self, *steps):
        self.steps = list(steps)
        self.calls = 0

    def chat(self, messages, tools):
        self.calls += 1
        step = self.steps.pop(0)
        if isinstance(step, Exception):
            raise step
        return step


def retrying(inner):
    waited = []
    return RetryingLLM(inner, sleep=waited.append), waited


def test_a_busy_provider_is_retried_and_the_pauses_grow():
    inner = Scripted(LLMError("x", status=503), LLMError("x", status=503), OK)
    llm, waited = retrying(inner)

    assert llm.chat([], []) is OK
    assert inner.calls == 3 and waited == [1, 2]


def test_it_recovers_on_the_second_attempt():
    inner = Scripted(LLMError("x", status=503), OK)
    llm, waited = retrying(inner)

    assert llm.chat([], []) is OK
    assert inner.calls == 2 and waited == [1]


@pytest.mark.parametrize(
    "error",
    [LLMError("x", status=429), LLMError("x", status=503), LLMError("x", timed_out=True)],
    ids=["rate limited", "overloaded", "timeout"],
)
def test_it_stops_after_three_retries_and_raises_the_last_error(error):
    inner = Scripted(*[error] * 4)
    llm, waited = retrying(inner)

    with pytest.raises(LLMError) as raised:
        llm.chat([], [])

    assert raised.value is error
    assert inner.calls == 4  # the first attempt and three retries
    assert waited == [1, 2, 4]


@pytest.mark.parametrize(
    "error",
    [
        LLMError("x", status=401),
        LLMError("x", status=403),
        LLMError("x", status=404),
        LLMError("x", status=400),
        LLMError("x", status=418),
        LLMError("a reply in the wrong shape"),
    ],
    ids=["401", "403", "404", "400", "other 4xx", "unknown"],
)
def test_failures_that_waiting_cannot_fix_fail_at_once(error):
    inner = Scripted(error, OK)
    llm, waited = retrying(inner)

    with pytest.raises(LLMError) as raised:
        llm.chat([], [])

    assert raised.value is error
    assert inner.calls == 1 and waited == []


def test_a_retry_after_header_is_respected_but_capped_at_ten_seconds():
    inner = Scripted(
        LLMError("x", status=429, retry_after=3),  # longer than the 1 s backoff: wait 3
        LLMError("x", status=429, retry_after=0.5),  # shorter than the 2 s backoff: keep 2
        LLMError("x", status=429, retry_after=120),  # absurd: capped at 10
        OK,
    )
    llm, waited = retrying(inner)

    assert llm.chat([], []) is OK
    assert waited == [3, 2, 10]


def test_other_exceptions_are_not_swallowed():
    inner = Scripted(KeyError("a bug, not a provider failure"))
    llm, waited = retrying(inner)

    with pytest.raises(KeyError):
        llm.chat([], [])

    assert waited == []


def test_a_success_waits_for_nothing():
    llm, waited = retrying(Scripted(OK))

    assert llm.chat([], []) is OK
    assert waited == []


def test_the_delays_can_be_replaced():
    inner = Scripted(LLMError("x", status=503), LLMError("x", status=503), OK)
    waited = []
    llm = RetryingLLM(inner, delays=(0.1, 0.2), sleep=waited.append)

    assert llm.chat([], []) is OK
    assert waited == [0.1, 0.2]


def test_the_defaults_are_one_two_and_four_seconds():
    assert llm_module.RETRY_DELAYS == (1, 2, 4)


# ---------- with the real HTTP adapter underneath ----------


def http(status, body=None, headers=None):
    return httpx.Response(status, json=body or {}, headers=headers, request=httpx.Request("POST", "http://llm.test"))


def test_a_503_then_a_stall_then_an_answer_works_end_to_end(monkeypatch):
    answers = [http(503), httpx.ReadTimeout("no answer"), http(200, {"choices": [{"message": {"content": "hello"}}]})]

    def post(*args, **kwargs):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(httpx, "post", post)
    llm, waited = retrying(OpenAICompatibleLLM("http://llm.test", "k", "m"))

    assert llm.chat([], []).content == "hello"
    assert waited == [1, 2]


def test_a_rejected_key_is_not_retried_with_the_real_adapter(monkeypatch):
    attempts = []
    monkeypatch.setattr(httpx, "post", lambda *a, **k: attempts.append(1) or http(401, {"error": {"message": "bad key"}}))
    llm, waited = retrying(OpenAICompatibleLLM("http://llm.test", "k", "m"))

    with pytest.raises(LLMError) as raised:
        llm.chat([], [])

    assert raised.value.kind is ErrorClass.AUTH
    assert len(attempts) == 1 and waited == []


def test_the_app_builds_a_retrying_model_only_when_it_is_configured(monkeypatch):
    for name in ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL"):
        monkeypatch.setenv(name, "x")
    assert isinstance(build_llm(), RetryingLLM)

    monkeypatch.delenv("LLM_MODEL")
    assert build_llm() is None
