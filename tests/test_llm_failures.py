"""What the customer is told, and what the server logs, when the language model fails.
The fake model raises errors; nothing here touches the network."""

import json
import logging

import pytest
from sqlalchemy import func, select

from app.agent.errors import FAILURE_MESSAGES, ErrorClass, failure_message
from app.agent.genie import ChatState, Genie
from app.agent.llm import LLMError
from app.models import Order
from tests.conftest import OPEN_ID, make_dish
from tests.fake_llm import FakeLLM, call, say

TIKKA = "D9010"
KEY = "plain-secret-value-98765"  # a made-up key that matches no known key shape: only the exact-match redaction can catch it

AS_ERROR = {  # one way to raise each class
    ErrorClass.RATE_LIMITED: LLMError("HTTP 429", status=429),
    ErrorClass.OVERLOADED: LLMError("HTTP 503", status=503),
    ErrorClass.AUTH: LLMError("HTTP 401", status=401),
    ErrorClass.MODEL_NOT_FOUND: LLMError("HTTP 404", status=404),
    ErrorClass.BAD_REQUEST: LLMError("HTTP 400", status=400),
    ErrorClass.TIMEOUT: LLMError("ReadTimeout", timed_out=True),
    ErrorClass.UNKNOWN: LLMError("an odd reply"),
}


@pytest.fixture
def menu(session):
    session.add_all([make_dish(TIKKA, OPEN_ID, price=250, name="Paneer Tikka", spice_level=4)])
    session.commit()


@pytest.fixture
def state(user):
    return ChatState(user_id=user.id)


def raises(error):
    def step(messages, tools):
        raise error

    return step


def chat(llm, state, message):
    return list(Genie(llm).reply(state, message))


def kinds(events):
    return [e["type"] for e in events]


def orders(session) -> int:
    session.expire_all()
    return session.scalar(select(func.count()).select_from(Order))


def preview_one_tikka(state):
    chat(FakeLLM(call("add_to_cart", restaurant_id=OPEN_ID, dish_id=TIKKA, quantity=1), say("Added."), say("Shall I?")),
         state, "order a paneer tikka")


# ---------- one message per class ----------


def test_every_class_has_its_own_message():
    assert set(FAILURE_MESSAGES) == set(ErrorClass)
    assert len(set(FAILURE_MESSAGES.values())) == len(ErrorClass)


def test_the_wording_for_the_common_cases():
    assert failure_message(ErrorClass.RATE_LIMITED) == "The AI service is rate-limited right now. Wait a minute and send again."
    assert failure_message(ErrorClass.OVERLOADED) == (
        "The AI model is busy right now. Try again in a minute, or ask the admin to switch models."
    )
    assert failure_message(ErrorClass.AUTH) == (
        "The AI service key is not accepted. The site owner needs to check the server configuration."
    )
    assert failure_message(ErrorClass.MODEL_NOT_FOUND) == (
        "The configured AI model is not available. The site owner needs to change the model setting."
    )
    assert failure_message(ErrorClass.UNKNOWN).startswith("Something went wrong with the AI service.")


@pytest.mark.parametrize("kind", list(ErrorClass), ids=lambda kind: kind.value)
def test_a_failure_shows_its_class_message_and_says_nothing_changed(session, user, menu, state, kind):
    events = chat(FakeLLM(raises(AS_ERROR[kind])), state, "paneer tikka please")

    assert kinds(events) == ["error", "done"]
    assert events[0]["message"].startswith(FAILURE_MESSAGES[kind])
    assert "Your cart has not changed and no order was placed." in events[0]["message"]
    assert events[0]["reason"] == kind.value
    assert orders(session) == 0 and state.history == []


def test_a_message_never_includes_the_providers_text_or_the_key(session, user, menu, state, monkeypatch, caplog):
    monkeypatch.setenv("LLM_API_KEY", KEY)
    caplog.set_level(logging.INFO, logger="twiggy.agent")
    error = LLMError(f"HTTP 401 (key {KEY})", status=401, provider_message=f"API key {KEY} is not valid for this project")

    events = chat(FakeLLM(raises(error)), state, "paneer tikka please")

    shown = json.dumps(events)
    assert KEY not in shown and "not valid for this project" not in shown
    assert KEY not in caplog.text  # nor in the server log
    assert all(KEY not in text for text in FAILURE_MESSAGES.values())


# ---------- the server log keeps the real cause ----------


def test_the_log_names_the_class_status_and_the_providers_words(session, user, menu, state, monkeypatch, caplog):
    monkeypatch.setenv("LLM_API_KEY", KEY)
    caplog.set_level(logging.INFO, logger="twiggy.agent")
    error = LLMError("HTTP 404", status=404, provider_message=f"models/gemini-x is not found (key {KEY})")

    chat(FakeLLM(raises(error)), state, "paneer tikka please")

    line = next(r.getMessage() for r in caplog.records if "LLM failed" in r.getMessage())
    assert "class=MODEL_NOT_FOUND" in line and "status=404" in line
    assert "models/gemini-x is not found" in line  # the real cause is there for the operator
    assert KEY not in line and "[redacted]" in line


def test_a_timeout_is_logged_with_no_status(session, user, menu, state, caplog):
    caplog.set_level(logging.INFO, logger="twiggy.agent")

    chat(FakeLLM(raises(AS_ERROR[ErrorClass.TIMEOUT])), state, "paneer tikka please")

    line = next(r.getMessage() for r in caplog.records if "LLM failed" in r.getMessage())
    assert "class=TIMEOUT" in line and "status=none" in line and "ReadTimeout" in line


# ---------- the line about the cart is always true ----------


def test_when_the_cart_changed_before_the_failure_it_says_so(session, user, menu, state):
    llm = FakeLLM(call("add_to_cart", restaurant_id=OPEN_ID, dish_id=TIKKA, quantity=2), raises(AS_ERROR[ErrorClass.OVERLOADED]))

    events = chat(llm, state, "two paneer tikka please")

    message = events[-2]["message"]
    assert kinds(events)[-2] == "error"
    assert "has not changed" not in message  # that would be a lie
    assert "2 x Paneer Tikka" in message and "Rs 500" in message and "No order was placed." in message
    assert orders(session) == 0


def test_when_an_order_was_placed_the_failure_shows_its_number(session, user, menu, state):
    preview_one_tikka(state)

    events = chat(FakeLLM(call("place_order"), raises(AS_ERROR[ErrorClass.RATE_LIMITED])), state, "yes")

    assert kinds(events) == ["tool_call", "tool_result", "message", "done"]
    text = events[2]["text"]
    assert text.startswith("Your order #1 has been placed.")
    assert FAILURE_MESSAGES[ErrorClass.RATE_LIMITED] in text
    assert "has not changed" not in text and "No order was placed" not in text
    assert orders(session) == 1


def test_when_a_preview_is_waiting_the_cart_is_shown_so_the_customer_can_still_say_yes(session, user, menu, state):
    preview_one_tikka(state)

    events = chat(FakeLLM(raises(AS_ERROR[ErrorClass.TIMEOUT])), state, "yes")

    assert kinds(events) == ["message", "done"]
    text = events[0]["text"]
    assert text.startswith(FAILURE_MESSAGES[ErrorClass.TIMEOUT])
    assert "Your cart has not changed and no order was placed." in text
    assert "Rs 250" in text and "Reply 'yes'" in text
    assert state.awaiting_yes and orders(session) == 0
