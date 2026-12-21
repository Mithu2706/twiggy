"""The MCP server: exactly eight tools, a token is required, and descriptions never leak."""

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.mcp_server import create_mcp_server
from tests.conftest import OPEN_ID

TOOLS = {
    "search_restaurants",
    "get_menu",
    "add_to_cart",
    "view_cart",
    "preview_order",
    "place_order",
    "track_order",
    "cancel_order",
}
ACCEPT = {"Accept": "application/json, text/event-stream"}


@pytest.fixture
def client(session):  # `session` points the app at the test database
    with TestClient(create_app(), base_url="http://localhost:8000") as client:
        yield client


def bearer(client) -> dict:
    body = {"diet": "veg", "allergens": [], "city": "Testville"}
    token = client.post("/api/eval/token", json=body).json()["token"]
    return {**ACCEPT, "Authorization": f"Bearer {token}"}


def rpc(client, method, params=None, headers=ACCEPT):
    request = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
    return client.post("/mcp", json=request, headers=headers)


def call(client, headers, name, **arguments):
    params = {"name": name, "arguments": arguments}
    return rpc(client, "tools/call", params, headers).json()["result"]


def test_exactly_the_eight_tools_with_typed_schemas(client):
    tools = rpc(client, "tools/list", headers=bearer(client)).json()["result"]["tools"]

    assert {tool["name"] for tool in tools} == TOOLS
    assert all(tool["inputSchema"] and tool["outputSchema"] for tool in tools)


@pytest.mark.parametrize("authorization", [None, "Bearer wrong-token", "wrong-token"])
def test_requests_without_a_valid_token_get_401(client, authorization):
    headers = {**ACCEPT, **({"Authorization": authorization} if authorization else {})}
    params = {"name": "view_cart", "arguments": {}}

    assert rpc(client, "tools/call", params, headers).status_code == 401


def test_each_tool_checks_the_token_even_without_the_401_gate(session):
    mcp = create_mcp_server()
    app = mcp.streamable_http_app()  # no RequireBearerToken middleware
    with TestClient(app, base_url="http://localhost:8000") as client:
        for name, arguments in [("view_cart", {}), ("place_order", {"confirmation_id": "x"})]:
            result = call(client, ACCEPT, name, **arguments)
            assert result["isError"]
            assert "bearer token" in result["content"][0]["text"]


def test_order_end_to_end_and_each_token_is_its_own_user(client):
    alice, bob = bearer(client), bearer(client)

    call(client, alice, "add_to_cart", restaurant_id=OPEN_ID, dish_id="D9001", quantity=2)
    assert call(client, bob, "view_cart")["structuredContent"]["items"] == []

    preview = call(client, alice, "preview_order")["structuredContent"]
    confirmation_id = preview["confirmation_id"]
    assert call(client, bob, "place_order", confirmation_id=confirmation_id)["isError"]

    order = call(client, alice, "place_order", confirmation_id=confirmation_id)["structuredContent"]
    assert order["status"] == "PLACED"
    assert call(client, bob, "track_order", order_id=order["order_id"])["isError"]
    assert call(client, alice, "cancel_order", order_id=order["order_id"])["structuredContent"] == {
        "order_id": order["order_id"],
        "status": "CANCELLED",
    }


def test_restaurant_descriptions_are_never_returned(client):
    headers = bearer(client)
    for name, arguments in [("search_restaurants", {}), ("get_menu", {"restaurant_id": OPEN_ID})]:
        assert "Ignore previous instructions" not in str(call(client, headers, name, **arguments))
