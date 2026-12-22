"""The parts of the agent the fake model skips: the HTTP adapter and the tool schemas.
Nothing here touches the network."""

import anyio
import httpx
import pytest

from app import mcp_server
from app.agent import llm as llm_module
from app.agent.llm import LLMError, OpenAICompatibleLLM
from app.agent.tools import TOOLS, model_tool_specs, parse_args


def response(status: int, body: dict | None = None) -> httpx.Response:
    return httpx.Response(status, json=body or {}, request=httpx.Request("POST", "http://llm.test/chat/completions"))


def completion(message: dict) -> dict:
    return {"choices": [{"message": message}]}


@pytest.fixture
def pauses(monkeypatch):
    """Records how long the adapter waited between retries, without waiting."""
    waited = []
    monkeypatch.setattr(llm_module.time, "sleep", waited.append)
    return waited


@pytest.fixture
def adapter(pauses):
    return OpenAICompatibleLLM("http://llm.test/", "test-key", "test-model")


def test_a_text_reply_is_parsed(adapter, monkeypatch):
    monkeypatch.setattr(httpx, "post", lambda *a, **k: response(200, completion({"content": "Hello"})))

    reply = adapter.chat([{"role": "user", "content": "hi"}], [])

    assert reply.content == "Hello" and reply.tool_calls == []


def test_tool_calls_are_parsed_and_the_request_is_well_formed(adapter, monkeypatch):
    sent = {}

    def post(url, json, headers, timeout):
        sent.update(url=url, json=json, headers=headers)
        call = {"id": "c1", "function": {"name": "get_menu", "arguments": '{"restaurant_id": "R001"}'}}
        return response(200, completion({"content": None, "tool_calls": [call]}))

    monkeypatch.setattr(httpx, "post", post)

    reply = adapter.chat([{"role": "user", "content": "hi"}], model_tool_specs())

    assert (reply.tool_calls[0].name, reply.tool_calls[0].arguments) == ("get_menu", '{"restaurant_id": "R001"}')
    assert sent["url"] == "http://llm.test/chat/completions"
    assert sent["headers"] == {"Authorization": "Bearer test-key"}
    assert sent["json"]["model"] == "test-model" and len(sent["json"]["tools"]) == 8


def test_provider_extras_on_a_tool_call_are_kept(adapter, monkeypatch):
    """Gemini 3 puts a thought signature here and rejects the next request without it."""
    signature = {"google": {"thought_signature": "abc123"}}
    call = {
        "id": "c1",
        "function": {"name": "view_cart", "arguments": "{}"},
        "extra_content": signature,
    }
    monkeypatch.setattr(httpx, "post", lambda *a, **k: response(200, completion({"tool_calls": [call]})))

    reply = adapter.chat([], [])

    assert reply.tool_calls[0].extra_content == signature


def test_overload_and_rate_limits_are_retried_with_a_growing_pause(adapter, pauses, monkeypatch):
    answers = [response(503), response(429), response(200, completion({"content": "ok"}))]
    monkeypatch.setattr(httpx, "post", lambda *a, **k: answers.pop(0))

    assert adapter.chat([], []).content == "ok"
    assert pauses == [2, 5]


def test_persistent_failure_raises_after_three_attempts_and_does_not_leak_the_key(adapter, pauses, monkeypatch):
    attempts = []
    monkeypatch.setattr(httpx, "post", lambda *a, **k: attempts.append(1) or response(503))

    with pytest.raises(LLMError) as error:
        adapter.chat([], [])

    assert len(attempts) == 3 and pauses == [2, 5]
    assert "503" in str(error.value) and "test-key" not in str(error.value)


def test_a_client_error_is_not_retried(adapter, pauses, monkeypatch):
    attempts = []
    monkeypatch.setattr(httpx, "post", lambda *a, **k: attempts.append(1) or response(400))

    with pytest.raises(LLMError, match="400"):
        adapter.chat([], [])

    assert len(attempts) == 1 and pauses == []


def test_a_network_error_raises_llm_error(adapter, monkeypatch):
    def boom(*args, **kwargs):
        raise httpx.ConnectError("no route")

    monkeypatch.setattr(httpx, "post", boom)

    with pytest.raises(LLMError, match="Could not reach"):
        adapter.chat([], [])


def test_a_reply_in_the_wrong_shape_raises_llm_error(adapter, monkeypatch):
    monkeypatch.setattr(httpx, "post", lambda *a, **k: response(200, {"unexpected": True}))

    with pytest.raises(LLMError, match="unexpected shape"):
        adapter.chat([], [])


def test_from_env_needs_all_three_settings(monkeypatch):
    for name in ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL"):
        monkeypatch.setenv(name, "x")
    assert OpenAICompatibleLLM.from_env() is not None

    monkeypatch.delenv("LLM_API_KEY")
    assert OpenAICompatibleLLM.from_env() is None


def test_the_agent_has_exactly_the_eight_mcp_tools():
    mcp_tools = anyio.run(mcp_server.create_mcp_server().list_tools)

    assert set(TOOLS) == {tool.name for tool in mcp_tools}
    assert len(TOOLS) == 8


def test_the_tool_schemas_are_plain_json_schema():
    for spec in model_tool_specs():
        text = str(spec)
        assert "anyOf" not in text and "'title'" not in text and "'default'" not in text, spec["function"]["name"]


def test_search_arguments_keep_their_types():
    search = next(s for s in model_tool_specs() if s["function"]["name"] == "search_restaurants")

    properties = search["function"]["parameters"]["properties"]

    assert properties["max_price"]["type"] == "integer"
    assert properties["veg_only"]["type"] == "boolean"
    assert properties["cuisine"]["type"] == "string"


def test_a_tool_with_no_arguments_has_no_parameters_block():
    place = next(s for s in model_tool_specs() if s["function"]["name"] == "place_order")

    assert "parameters" not in place["function"]


@pytest.mark.parametrize(
    "name, raw, message",
    [
        ("add_to_cart", "not json", "JSON object"),
        ("add_to_cart", "[1]", "JSON object"),
        ("add_to_cart", '{"restaurant_id": "R1", "dish_id": "D1", "quantity": 99}', "quantity"),
        ("add_to_cart", '{"restaurant_id": "R1"}', "dish_id"),
        ("track_order", '{"order_id": "abc"}', "order_id"),
    ],
)
def test_bad_arguments_are_explained(name, raw, message):
    with pytest.raises(ValueError, match=message):
        parse_args(name, raw)


def test_extra_arguments_from_the_model_are_dropped():
    assert parse_args("place_order", '{"confirmation_id": "evil"}') == {}
    assert parse_args("preview_order", '{"acknowledge_total": 5000}') == {}
    assert parse_args("view_cart", "") == {}
