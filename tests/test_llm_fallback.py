"""Switching to another model, and only when the main one is overloaded."""

import logging

import httpx
import pytest

from app import config
from app.agent import llm as llm_module
from app.agent.errors import ErrorClass
from app.agent.llm import FallbackLLM, LLMError, LLMReply, RetryingLLM, build_llm


class Model:
    """Answers or fails as told, and counts how often it was asked."""

    def __init__(self, answer: str | LLMError):
        self.answer = answer
        self.calls = 0

    def chat(self, messages, tools):
        self.calls += 1
        if isinstance(self.answer, LLMError):
            raise self.answer
        return LLMReply(content=self.answer)


OVERLOADED = LLMError("HTTP 503", status=503)


def test_an_overloaded_main_model_hands_over_to_the_fallback():
    primary, fallback = Model(OVERLOADED), Model("from the fallback")

    reply = FallbackLLM(primary, [("backup", fallback)]).chat([], [])

    assert reply.content == "from the fallback"
    assert (primary.calls, fallback.calls) == (1, 1)


def test_a_healthy_main_model_never_touches_the_fallback():
    primary, fallback = Model("from the main model"), Model("unused")

    assert FallbackLLM(primary, [("backup", fallback)]).chat([], []).content == "from the main model"
    assert fallback.calls == 0


@pytest.mark.parametrize(
    "error",
    [
        LLMError("HTTP 401", status=401),
        LLMError("HTTP 403", status=403),
        LLMError("HTTP 404", status=404),
        LLMError("HTTP 400", status=400),
        LLMError("HTTP 429", status=429),
        LLMError("ReadTimeout", timed_out=True),
        LLMError("a reply in the wrong shape"),
    ],
    ids=["401", "403", "404", "400", "429", "timeout", "unknown"],
)
def test_nothing_but_overload_triggers_the_fallback(error):
    primary, fallback = Model(error), Model("unused")

    with pytest.raises(LLMError) as raised:
        FallbackLLM(primary, [("backup", fallback)]).chat([], [])

    assert raised.value is error  # the customer hears the real reason
    assert fallback.calls == 0


def test_a_failing_fallback_is_skipped_and_each_is_tried_once():
    first, second, third = Model(OVERLOADED), Model("from the second backup"), Model("unused")
    broken = Model(LLMError("HTTP 404", status=404))  # a mistyped fallback name

    reply = FallbackLLM(first, [("typo", broken), ("second", second), ("third", third)]).chat([], [])

    assert reply.content == "from the second backup"
    assert (broken.calls, second.calls, third.calls) == (1, 1, 0)


def test_if_every_fallback_fails_the_main_models_error_is_raised_and_the_rest_is_logged(caplog):
    caplog.set_level(logging.INFO, logger="app.agent.llm")
    broken = Model(LLMError("HTTP 401", status=401))

    with pytest.raises(LLMError) as raised:
        FallbackLLM(Model(OVERLOADED), [("backup", broken), ("other", Model(OVERLOADED))]).chat([], [])

    assert raised.value is OVERLOADED and raised.value.kind is ErrorClass.OVERLOADED
    assert "model=backup also failed: class=AUTH status=401" in caplog.text
    assert "model=other also failed: class=OVERLOADED status=503" in caplog.text


def test_the_log_says_which_model_answered(caplog):
    caplog.set_level(logging.INFO, logger="app.agent.llm")

    FallbackLLM(Model(OVERLOADED), [("backup-model", Model("hi"))], primary_name="main-model").chat([], [])

    assert "answered by fallback model=backup-model because main-model stayed overloaded" in caplog.text


# ---------- configuration ----------


def test_the_fallback_list_is_empty_by_default_and_parsed_cleanly(monkeypatch):
    monkeypatch.setenv("LLM_MODEL", "main")
    monkeypatch.delenv("LLM_FALLBACK_MODELS", raising=False)
    assert config.llm_fallback_models() == []

    monkeypatch.setenv("LLM_FALLBACK_MODELS", " b , c,, b ,main")
    assert config.llm_fallback_models() == ["b", "c"]  # trimmed, no blanks, no repeats, not the main model


def configure(monkeypatch, fallbacks):
    monkeypatch.setenv("LLM_BASE_URL", "http://llm.test")
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.setenv("LLM_MODEL", "main")
    monkeypatch.setenv("LLM_FALLBACK_MODELS", fallbacks)
    monkeypatch.setattr(llm_module.time, "sleep", lambda seconds: None)  # the retries wait for nothing


def test_without_fallback_models_the_app_builds_no_fallback_layer(monkeypatch):
    configure(monkeypatch, "")

    assert isinstance(build_llm(), RetryingLLM)


def test_end_to_end_the_main_model_is_retried_first_and_only_then_the_fallback_is_asked(monkeypatch):
    configure(monkeypatch, "backup")
    asked = []

    def post(url, json, headers, timeout):
        asked.append(json["model"])
        request = httpx.Request("POST", url)
        if json["model"] == "main":
            return httpx.Response(503, json={"error": {"message": "high demand"}}, request=request)
        return httpx.Response(200, json={"choices": [{"message": {"content": "from backup"}}]}, request=request)

    monkeypatch.setattr(httpx, "post", post)

    reply = build_llm().chat([], [])

    assert reply.content == "from backup"
    assert asked == ["main", "main", "main", "main", "backup"]  # the first try and 3 retries, then one try


def test_end_to_end_a_rejected_key_never_reaches_the_fallback(monkeypatch):
    configure(monkeypatch, "backup")
    asked = []

    def post(url, json, headers, timeout):
        asked.append(json["model"])
        return httpx.Response(401, json={}, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", post)

    with pytest.raises(LLMError) as raised:
        build_llm().chat([], [])

    assert raised.value.kind is ErrorClass.AUTH and asked == ["main"]
