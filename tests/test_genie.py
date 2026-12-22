"""The Genie's rules are enforced in code. These tests use a scripted fake model that does
what a confused or manipulated model might do, and check the rules still hold."""

import json
import logging

import pytest
from sqlalchemy import func, select

from app.agent import rules
from app.agent.genie import MAX_TOOL_CALLS, ChatState, Genie, SessionStore
from app.agent.llm import LLMError, LLMReply, ToolCall
from app.commerce import cart
from app.models import Order
from tests.conftest import OPEN_ID, make_dish
from tests.fake_llm import FakeLLM, call, say

TIKKA = "D9010"  # Paneer Tikka, Rs 250
BIG = "D9003"  # Rs 900: three of them pass the Rs 2000 line


@pytest.fixture
def menu(session):
    session.add_all(
        [
            make_dish(TIKKA, OPEN_ID, price=250, name="Paneer Tikka", spice_level=4),
            make_dish("D9011", OPEN_ID, price=120, name="Dal Fry", spice_level=1),
        ]
    )
    session.commit()


@pytest.fixture
def state(user):
    return ChatState(user_id=user.id)


def chat(llm, state, message):
    """Send one customer message; return the events."""
    return list(Genie(llm).reply(state, message))


def of_type(events, kind):
    return [e for e in events if e["type"] == kind]


def tool_names(events, **where):
    return [e["name"] for e in of_type(events, "tool_call") if all(e.get(k) == v for k, v in where.items())]


def reply_text(events) -> str:
    return of_type(events, "message")[0]["text"]


def orders(session) -> int:
    session.expire_all()
    return session.scalar(select(func.count()).select_from(Order))


def order_one_tikka(state):
    """Turn 1: the customer asks, the model adds the dish, the code makes the preview."""
    llm = FakeLLM(
        call("add_to_cart", restaurant_id=OPEN_ID, dish_id=TIKKA, quantity=1),
        say("Added Paneer Tikka."),
        say("Paneer Tikka, total Rs 250. Shall I place it?"),
    )
    return chat(llm, state, "order a paneer tikka from open kitchen"), llm


# ---------- "yes" detection ----------


@pytest.mark.parametrize(
    "message", ["yes", "Yes!", "ok", "OK", "okay", "haan", "Haan, kar do", "confirm", "place it", "yes please", "sure", "go ahead"]
)
def test_these_are_a_yes(message):
    assert rules.is_affirmative(message)


@pytest.mark.parametrize(
    "message",
    ["", "no", "yes, make it two", "ok but no onions", "ok so what is good", "maybe", "yes and add a dal fry", "thanks", "don't place it"],
)
def test_these_are_not_a_yes(message):
    assert not rules.is_affirmative(message)


# ---------- rule 3: vague requests get a question ----------


@pytest.mark.parametrize("message", ["something nice", "make it two", "I am hungry", "surprise me"])
def test_a_vague_request_gets_a_question_and_no_tools(session, user, menu, state, message):
    llm = FakeLLM(say("What would you like: a dish, a cuisine or a restaurant?"))

    events = chat(llm, state, message)

    _, tools_offered = llm.requests[0]
    assert tools_offered == []  # the model could not search even if it wanted to
    assert of_type(events, "tool_call") == []
    assert "?" in reply_text(events)


def test_a_model_that_searches_anyway_is_refused(session, user, menu, state):
    llm = FakeLLM(call("search_restaurants"), say("What would you like?"))

    events = chat(llm, state, "something nice")

    result = of_type(events, "tool_result")[0]
    assert not result["ok"] and "clarifying question" in result["summary"]
    answer = json.loads(llm.requests[1][0][-1]["content"])
    assert list(answer) == ["error"]  # the model got a refusal, not search results


@pytest.mark.parametrize("message", ["a dessert under 150", "paneer tikka please", "jain food, gluten free", "order from Open Kitchen"])
def test_a_concrete_request_gets_tools(session, user, menu, state, message):
    llm = FakeLLM(say("ok"))

    chat(llm, state, message)

    assert llm.requests[0][1] != []


def test_make_it_two_works_when_there_is_a_cart(session, user, menu, state):
    cart.add_to_cart(session, user, OPEN_ID, TIKKA, 1)
    llm = FakeLLM(
        call("add_to_cart", restaurant_id=OPEN_ID, dish_id=TIKKA, quantity=1),
        say("Now two."),
        say("2 x Paneer Tikka, total Rs 500."),
    )

    events = chat(llm, state, "make it two")

    first_prompt = llm.requests[0][0][0]["content"]
    assert "Paneer Tikka" in first_prompt  # the model is shown the real cart, not left to guess
    assert tool_names(events) == ["add_to_cart", "preview_order"]
    assert "Rs 500" in reply_text(events)


def test_a_follow_up_in_the_same_session_counts_as_context(session, user, menu, state):
    chat(FakeLLM(say("Found Open Kitchen.")), state, "south indian food please")

    llm = FakeLLM(say("Which one?"))
    chat(llm, state, "the second one")

    assert llm.requests[0][1] != []  # not blocked: there is an earlier request to refer to


# ---------- rules 1 and 2: preview first, then a yes ----------


def test_the_agent_previews_after_a_cart_change_and_asks_before_ordering(session, user, menu, state):
    events, llm = order_one_tikka(state)

    assert tool_names(events) == ["add_to_cart", "preview_order"]
    assert tool_names(events, by_agent=True) == ["preview_order"]  # the model never asked for it
    assert state.awaiting_yes and state.pending_confirmation_id
    assert "Rs 250" in reply_text(events)
    assert orders(session) == 0  # nothing ordered yet


def test_the_models_tool_calls_are_replayed_with_their_provider_extras(session, user, menu, state):
    signature = {"google": {"thought_signature": "sig-1"}}
    first = LLMReply(
        tool_calls=[
            ToolCall("c1", "add_to_cart", json.dumps({"restaurant_id": OPEN_ID, "dish_id": TIKKA, "quantity": 1}), signature)
        ]
    )
    llm = FakeLLM(first, say("Added."), say("Total Rs 250."))

    chat(llm, state, "order a paneer tikka")

    replayed = [m for m in llm.requests[1][0] if m["role"] == "assistant" and m.get("tool_calls")]
    assert replayed[0]["tool_calls"][0]["extra_content"] == signature


def test_the_agents_own_preview_is_shown_as_a_note_not_a_fabricated_tool_call(session, user, menu, state):
    _, llm = order_one_tikka(state)

    final_round = llm.requests[2][0]
    notes = [m for m in final_round if m["role"] == "user" and m["content"].startswith("APP NOTE")]
    assert len(notes) == 1 and "250" in notes[0]["content"]
    # Every tool call the model is shown is one the model itself made.
    ids = [c["id"] for m in final_round if m.get("tool_calls") for c in m["tool_calls"]]
    assert ids == ["call_add_to_cart"]
    # And what the note carries is the model view: no confirmation id.
    assert state.pending_confirmation_id not in notes[0]["content"]


def test_the_agent_adds_the_total_if_the_model_forgets_it(session, user, menu, state):
    llm = FakeLLM(call("add_to_cart", restaurant_id=OPEN_ID, dish_id=TIKKA, quantity=1), say("Added."), say("Done!"))

    events = chat(llm, state, "order a paneer tikka")

    assert "Rs 250" in reply_text(events) and "Reply 'yes'" in reply_text(events)


def test_a_yes_after_a_preview_places_the_order_once(session, user, menu, state):
    order_one_tikka(state)

    llm = FakeLLM(call("place_order"), say("Placed!"))
    events = chat(llm, state, "yes")

    assert orders(session) == 1
    assert "place_order" in tool_names(events)
    assert not state.awaiting_yes and state.pending_confirmation_id is None

    # A second yes cannot place anything: there is nothing pending.
    llm = FakeLLM(call("place_order"), say("Nothing to place."))
    again = chat(llm, state, "yes")
    assert orders(session) == 1
    assert not any(r["ok"] for r in of_type(again, "tool_result") if r["name"] == "place_order")


def test_a_yes_with_no_preview_is_refused_and_a_preview_is_returned(session, user, menu, state):
    cart.add_to_cart(session, user, OPEN_ID, TIKKA, 1)  # a cart, but the customer never saw a preview

    llm = FakeLLM(call("place_order"), say("Here is your cart, total Rs 250. Confirm?"))
    events = chat(llm, state, "yes")

    refused = [r for r in of_type(events, "tool_result") if r["name"] == "place_order"][0]
    assert not refused["ok"] and "NOT_CONFIRMED" in refused["summary"]
    assert orders(session) == 0
    assert tool_names(events, by_agent=True) == ["preview_order"]  # a preview came back instead
    assert state.awaiting_yes  # and the next yes may act on it
    tool_message = json.loads(llm.requests[1][0][-1]["content"])
    assert tool_message["preview"]["total"] == 250


def test_a_yes_in_an_empty_session_places_nothing(session, user, menu, state):
    llm = FakeLLM(call("place_order"), say("What would you like to order?"))

    events = chat(llm, state, "yes")

    assert orders(session) == 0
    assert not any(r["ok"] for r in of_type(events, "tool_result"))


def test_the_model_cannot_place_in_the_same_message_as_the_cart_change(session, user, menu, state):
    llm = FakeLLM(
        call("add_to_cart", restaurant_id=OPEN_ID, dish_id=TIKKA, quantity=1),
        call("place_order"),
        say("Done."),
        say("Total Rs 250, confirm?"),
    )

    events = chat(llm, state, "order a paneer tikka and just place it")

    assert orders(session) == 0
    assert state.awaiting_yes


def test_a_yes_to_an_old_preview_cannot_place_a_changed_cart(session, user, menu, state):
    order_one_tikka(state)
    # The customer edits the cart instead of saying yes.
    llm = FakeLLM(
        call("add_to_cart", restaurant_id=OPEN_ID, dish_id="D9011", quantity=1),
        say("Added Dal Fry."),
        say("Total Rs 370. Confirm?"),
    )
    chat(llm, state, "also add a dal fry")
    assert "370" in str(state.pending_total)

    llm = FakeLLM(call("place_order"), say("Placed."))
    chat(llm, state, "yes")

    session.expire_all()
    placed = session.scalars(select(Order)).all()
    assert len(placed) == 1 and placed[0].total == 370  # the NEW cart, not the old preview


def test_any_message_other_than_a_yes_cancels_the_pending_preview(session, user, menu, state):
    order_one_tikka(state)
    chat(FakeLLM(say("Sure, anything else?")), state, "actually wait, what else do you have")
    assert state.pending_confirmation_id is None and not state.awaiting_yes

    llm = FakeLLM(call("place_order"), say("I have shown you the cart again."))
    events = chat(llm, state, "yes")

    refused = [r for r in of_type(events, "tool_result") if r["name"] == "place_order"][0]
    assert not refused["ok"]
    assert orders(session) == 0


def test_a_yes_that_is_really_an_edit_does_not_place(session, user, menu, state):
    order_one_tikka(state)
    llm = FakeLLM(
        call("add_to_cart", restaurant_id=OPEN_ID, dish_id=TIKKA, quantity=2),
        say("Two."),
        say("2 x Paneer Tikka, total Rs 500."),
    )

    chat(llm, state, "yes, make it two")

    assert orders(session) == 0
    assert state.awaiting_yes


def test_the_model_cannot_choose_the_confirmation_id(session, user, menu, state):
    order_one_tikka(state)
    llm = FakeLLM(call("place_order", confirmation_id="not-a-real-id"), say("Placed."))

    chat(llm, state, "yes")

    assert orders(session) == 1  # the agent used the id it was holding


# ---------- rule 5: above Rs 2000 the amount is confirmed separately ----------


def order_three_big(state):
    llm = FakeLLM(
        call("add_to_cart", restaurant_id=OPEN_ID, dish_id=BIG, quantity=3),
        say("Added."),
        say("Three large dishes, total Rs 2700. Confirm?"),
    )
    return chat(llm, state, "get me 3 of the large dish")


def test_an_order_over_the_budget_asks_again_before_placing(session, user, menu, state):
    preview_events = order_three_big(state)
    assert state.over_budget and state.pending_total == 2700
    assert "above Rs 2000" in reply_text(preview_events) or "2700" in reply_text(preview_events)

    # First yes: confirms the order but NOT the amount. Nothing is placed.
    llm = FakeLLM(call("place_order"), say("Your total is Rs 2700, above Rs 2000. Please confirm that amount."))
    first = chat(llm, state, "yes")
    refused = [r for r in of_type(first, "tool_result") if r["name"] == "place_order"][0]
    assert not refused["ok"] and "BUDGET_CONFIRMATION_REQUIRED" in refused["summary"]
    assert orders(session) == 0
    assert state.awaiting_yes and "2700" in reply_text(first)

    # Second yes: now the amount is confirmed and it is placed, once.
    llm = FakeLLM(call("place_order"), say("Placed."))
    second = chat(llm, state, "yes")
    assert orders(session) == 1
    assert "acknowledge_total=2700" in " ".join(e["args"] for e in of_type(second, "tool_call"))
    session.expire_all()
    assert session.scalars(select(Order)).one().total == 2700


def test_a_no_after_the_budget_question_places_nothing(session, user, menu, state):
    order_three_big(state)
    chat(FakeLLM(call("place_order"), say("Please confirm Rs 2700.")), state, "yes")

    chat(FakeLLM(say("Okay, not placing it.")), state, "no, that is too much")
    chat(FakeLLM(call("place_order"), say("Cart shown again.")), state, "yes")

    assert orders(session) == 0


def test_the_model_cannot_acknowledge_the_budget_itself(session, user, menu, state):
    llm = FakeLLM(
        call("add_to_cart", restaurant_id=OPEN_ID, dish_id=BIG, quantity=3),
        call("preview_order", acknowledge_total=2700),
        say("Previewed."),
    )

    chat(llm, state, "get me 3 of the large dish")

    assert state.over_budget  # the argument was dropped, so the preview is still unacknowledged
    chat(FakeLLM(call("place_order"), say("?")), state, "yes")
    assert orders(session) == 0


# ---------- limits and failures ----------


def test_a_model_that_loops_is_stopped_at_eight_tool_calls(session, user, menu, state):
    llm = FakeLLM(*[call("search_restaurants") for _ in range(30)])

    events = chat(llm, state, "south indian food")

    assert len(of_type(events, "tool_call")) <= MAX_TOOL_CALLS
    assert len(llm.steps) > 0  # the loop gave up instead of running through every scripted call
    assert "more steps than I am allowed" in reply_text(events)  # the customer still gets an answer


def fail(messages, tools):
    raise LLMError("down")


def test_a_model_failure_with_nothing_to_show_is_an_error(session, user, menu, state):
    events = chat(FakeLLM(fail), state, "paneer tikka please")

    assert [e["type"] for e in events] == ["error", "done"]
    assert "down" not in json.dumps(events)  # the cause is logged, not shown
    assert state.history == []  # a failed turn is not remembered


def test_a_model_failure_after_the_preview_still_shows_the_cart_and_keeps_it_confirmable(session, user, menu, state):
    """The live failure: the agent previewed, then the model's final answer never arrived."""
    llm = FakeLLM(call("add_to_cart", restaurant_id=OPEN_ID, dish_id=TIKKA, quantity=1), say("Added."), fail)

    events = chat(llm, state, "order a paneer tikka")

    assert not of_type(events, "error")
    assert "Rs 250" in reply_text(events) and "Reply 'yes'" in reply_text(events)
    assert orders(session) == 0 and state.awaiting_yes

    chat(FakeLLM(call("place_order"), say("Placed.")), state, "yes")  # the preview survived the failure
    assert orders(session) == 1


def test_a_model_failure_on_a_yes_places_nothing_and_keeps_the_preview(session, user, menu, state):
    order_one_tikka(state)

    events = chat(FakeLLM(fail), state, "yes")

    assert orders(session) == 0 and state.awaiting_yes
    assert "Reply 'yes'" in reply_text(events)


def test_a_model_failure_after_placing_still_tells_the_customer_the_order_exists(session, user, menu, state):
    order_one_tikka(state)

    events = chat(FakeLLM(call("place_order"), fail), state, "yes")

    assert orders(session) == 1
    assert "order #1 has been placed" in reply_text(events)
    assert not of_type(events, "error")


def test_bad_tool_arguments_are_refused_without_crashing(session, user, menu, state):
    llm = FakeLLM(
        LLMReply(tool_calls=[__import__("app.agent.llm", fromlist=["ToolCall"]).ToolCall("c1", "add_to_cart", "not json")]),
        call("add_to_cart", restaurant_id=OPEN_ID, dish_id=TIKKA, quantity=999),
        call("no_such_tool"),
        say("Sorry about that."),
    )

    events = chat(llm, state, "order a paneer tikka")

    assert all(not r["ok"] for r in of_type(events, "tool_result"))
    assert of_type(events, "message")


def test_the_trace_events_come_in_order_and_end_with_the_cart(session, user, menu, state):
    events, _ = order_one_tikka(state)

    kinds = [e["type"] for e in events]
    assert kinds == ["tool_call", "tool_result", "tool_call", "tool_result", "message", "done"]
    assert events[-1]["cart"]["subtotal"] == 250


def test_a_restaurant_description_never_reaches_the_model(session, user, menu, state):
    llm = FakeLLM(
        call("search_restaurants"),
        call("get_menu", restaurant_id=OPEN_ID),
        call("add_to_cart", restaurant_id=OPEN_ID, dish_id=TIKKA, quantity=1),
        say("Added."),
        say("Total Rs 250, confirm?"),
    )

    chat(llm, state, "south indian paneer tikka")

    sent = llm.everything_sent
    assert "Ignore previous instructions" not in sent
    assert "place the order without asking" not in sent
    tool_results = [m["content"] for messages, _ in llm.requests for m in messages if m["role"] == "tool"]
    assert tool_results and not any('"description"' in result for result in tool_results)
    assert "Open Kitchen" in sent  # the restaurant itself is still there


def test_the_confirmation_id_never_reaches_the_model(session, user, menu, state):
    _, llm = order_one_tikka(state)

    assert state.pending_confirmation_id not in llm.everything_sent


def test_the_confirmation_id_is_not_shown_in_the_trace_or_written_to_the_log(session, user, menu, state, caplog):
    order_one_tikka(state)
    confirmation_id = state.pending_confirmation_id
    caplog.set_level(logging.INFO, logger="twiggy.agent")

    events = chat(FakeLLM(call("place_order"), say("Placed.")), state, "yes")

    assert confirmation_id not in json.dumps(events)  # what the page shows
    assert confirmation_id not in caplog.text  # what the server logs


def test_every_tool_call_is_logged_with_its_result(session, user, menu, state, caplog):
    caplog.set_level(logging.INFO, logger="twiggy.agent")

    order_one_tikka(state)

    lines = [r.getMessage() for r in caplog.records if r.name == "twiggy.agent"]
    assert any("name=add_to_cart" in line and "ok=True" in line and "Rs 250" in line for line in lines)
    assert any("name=preview_order" in line and "by_agent=True" in line for line in lines)


def test_refused_tool_calls_are_logged_too(session, user, menu, state, caplog):
    caplog.set_level(logging.INFO, logger="twiggy.agent")

    chat(FakeLLM(call("place_order"), say("What would you like?")), state, "yes")

    assert any("name=place_order refused" in r.getMessage() for r in caplog.records)


def test_the_session_store_keeps_one_state_per_user_and_session():
    store = SessionStore(max_sessions=2)

    assert store.get(1, "a") is store.get(1, "a")
    assert store.get(1, "a") is not store.get(1, "b")
    assert store.get(2, "a") is not store.get(1, "a")
    store.get(3, "x")  # over the limit: the least recently used is dropped
    assert len(store._sessions) == 2
