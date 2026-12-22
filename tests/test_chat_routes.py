"""POST /api/chat, GET /api/cart and the web page. The model is always a fake."""

import json

import pytest
from fastapi.testclient import TestClient

from app import auth
from app.agent.llm import LLMError
from app.main import create_app
from app.routes import chat_routes
from tests.conftest import OPEN_ID, make_dish
from tests.fake_llm import FakeLLM, call, say

TIKKA = "D9010"


@pytest.fixture
def menu(session):
    session.add(make_dish(TIKKA, OPEN_ID, price=250, name="Paneer Tikka"))
    session.commit()


@pytest.fixture
def token(session, user):
    value = auth.issue_token(session, user)
    session.commit()
    return value


@pytest.fixture
def web(session, menu):
    """Returns (client, set_llm): the app with a scripted model of the test's choosing."""
    app = create_app()
    holder = {"llm": None}
    app.dependency_overrides[chat_routes.get_llm] = lambda: holder["llm"]
    with TestClient(app, base_url="http://localhost:8000") as client:

        def set_llm(*steps):
            holder["llm"] = FakeLLM(*steps)
            return holder["llm"]

        yield client, set_llm


def auth_header(token):
    return {"Authorization": f"Bearer {token}"}


def read_events(response) -> list[dict]:
    """Parse a Server-Sent Events body into the events it carries."""
    assert response.headers["content-type"].startswith("text/event-stream")
    blocks = [b for b in response.text.split("\n\n") if b.strip()]
    assert all(b.startswith("data: ") for b in blocks)
    return [json.loads(b[len("data: "):]) for b in blocks]


def post_chat(client, token, message, session_id="s1"):
    return client.post(
        "/api/chat", json={"message": message, "session_id": session_id}, headers=auth_header(token)
    )


def test_chat_streams_the_trace_then_the_reply_then_the_cart(web, token):
    client, set_llm = web
    set_llm(
        call("add_to_cart", restaurant_id=OPEN_ID, dish_id=TIKKA, quantity=2),
        say("Added."),
        say("2 x Paneer Tikka, total Rs 500. Confirm?"),
    )

    events = read_events(post_chat(client, token, "order two paneer tikka"))

    assert [e["type"] for e in events] == ["tool_call", "tool_result", "tool_call", "tool_result", "message", "done"]
    assert events[0]["name"] == "add_to_cart" and "dish_id=D9010" in events[0]["args"]
    assert events[2]["name"] == "preview_order" and events[2]["by_agent"] is True
    assert "Rs 500" in events[4]["text"]
    assert events[5]["cart"]["subtotal"] == 500  # the page's cart panel is refreshed from this


def test_the_conversation_continues_in_the_same_session(web, token):
    client, set_llm = web
    set_llm(call("add_to_cart", restaurant_id=OPEN_ID, dish_id=TIKKA, quantity=1), say("Added."), say("Total Rs 250."))
    post_chat(client, token, "order a paneer tikka")

    set_llm(call("place_order"), say("Placed."))
    events = read_events(post_chat(client, token, "yes"))

    placed = [e for e in events if e["type"] == "tool_result" and e["name"] == "place_order"]
    assert placed[0]["ok"] and "PLACED" in placed[0]["summary"]
    assert events[-1]["cart"]["items"] == []  # ordered, so the cart panel empties


def test_another_session_does_not_inherit_the_pending_preview(web, token):
    client, set_llm = web
    set_llm(call("add_to_cart", restaurant_id=OPEN_ID, dish_id=TIKKA, quantity=1), say("Added."), say("Total Rs 250."))
    post_chat(client, token, "order a paneer tikka", session_id="first")

    set_llm(call("place_order"), say("Cart shown."))
    events = read_events(post_chat(client, token, "yes", session_id="second"))

    placed = [e for e in events if e["type"] == "tool_result" and e["name"] == "place_order"]
    assert not placed[0]["ok"]  # a yes in a different chat confirms nothing


def test_chat_needs_a_token(web):
    client, set_llm = web
    set_llm(say("hi"))

    assert client.post("/api/chat", json={"message": "hi"}).status_code == 401
    assert client.post("/api/chat", json={"message": "hi"}, headers=auth_header("nope")).status_code == 401


def test_chat_reports_a_missing_model_setup(web, token):
    client, _ = web  # no model set

    response = post_chat(client, token, "hi")

    assert response.status_code == 503 and "LLM_API_KEY" in response.json()["detail"]


@pytest.mark.parametrize("body", [{"message": ""}, {"message": "x" * 501}, {}, {"message": "hi", "session_id": "x" * 65}])
def test_chat_rejects_bad_messages(web, token, body):
    client, set_llm = web
    set_llm(say("hi"))

    assert client.post("/api/chat", json=body, headers=auth_header(token)).status_code == 422


def test_chat_is_rate_limited_per_user(web, token, session, make_user):
    client, set_llm = web
    set_llm(*[say("hi") for _ in range(chat_routes.MESSAGES_PER_MINUTE + 5)])

    codes = [post_chat(client, token, "hello there").status_code for _ in range(chat_routes.MESSAGES_PER_MINUTE + 1)]

    assert codes[:-1] == [200] * chat_routes.MESSAGES_PER_MINUTE and codes[-1] == 429
    other = make_user("b@eval.twiggy.test")
    other_token = auth.issue_token(session, other)
    session.commit()
    assert post_chat(client, other_token, "hello there").status_code == 200  # someone else is unaffected


def test_a_model_failure_arrives_as_an_event_not_a_crash(web, token):
    client, set_llm = web

    def fail(messages, tools):
        raise LLMError("down")

    set_llm(fail)

    response = post_chat(client, token, "paneer tikka")

    assert response.status_code == 200
    events = read_events(response)
    assert [e["type"] for e in events] == ["error", "done"]
    assert "down" not in json.dumps(events)  # the cause is logged, not shown


def test_the_cart_endpoint_matches_what_the_agent_built(web, token):
    client, set_llm = web
    assert client.get("/api/cart", headers=auth_header(token)).json()["items"] == []
    set_llm(call("add_to_cart", restaurant_id=OPEN_ID, dish_id=TIKKA, quantity=3), say("Added."), say("Rs 750"))
    post_chat(client, token, "order three paneer tikka")

    cart = client.get("/api/cart", headers=auth_header(token)).json()

    assert cart["subtotal"] == 750 and cart["items"][0]["quantity"] == 3
    assert client.get("/api/cart").status_code == 401


def test_the_home_page_is_served_with_safe_headers(web):
    client, _ = web

    response = client.get("/")

    assert response.status_code == 200 and "Twiggy Genie" in response.text
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
    assert response.headers["x-content-type-options"] == "nosniff"


def test_the_page_never_writes_untrusted_text_with_inner_html(web):
    client, _ = web

    page = client.get("/").text

    assert "innerHTML" not in page and "insertAdjacentHTML" not in page and "document.write" not in page


def test_mcp_still_works_next_to_the_page(web, token):
    client, _ = web

    assert client.post("/mcp", json={}).status_code == 401  # the mount and its token check are untouched
