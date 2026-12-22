"""The tools the Genie may use.

Each one calls the same service function as the MCP tool of the same name, so the rules in
app/commerce and app/confirmations apply identically. The agent does not go through HTTP.
"""

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy.orm import Session

from app import confirmations, db
from app.agent.context import for_model
from app.commerce import CommerceError, cart, orders, search
from app.models import User
from app.schemas import (
    CartView,
    Menu,
    OrderCancelled,
    OrderPlaced,
    OrderPreview,
    OrderTracking,
    SearchResults,
)

logger = logging.getLogger(__name__)


# What the model may pass. Anything extra it sends is ignored.
class SearchArgs(BaseModel):
    cuisine: str | None = None
    veg_only: bool = False
    max_price: int | None = Field(None, gt=0, description="Rupees per dish")
    min_rating: float | None = None
    city: str | None = Field(None, description="Defaults to the customer's city")


class MenuArgs(BaseModel):
    restaurant_id: str


class AddArgs(BaseModel):
    restaurant_id: str
    dish_id: str
    quantity: int = Field(1, ge=0, le=cart.MAX_QUANTITY, description="1 to 20 adds that many; 0 removes the dish")


class OrderArgs(BaseModel):
    order_id: int


class NoArgs(BaseModel):
    pass


@dataclass(frozen=True)
class Tool:
    description: str
    args_model: type[BaseModel]
    handler: Callable[[Session, User, dict], BaseModel]


# preview_order and place_order take no arguments from the model. The agent code supplies
# acknowledge_total and confirmation_id itself (see genie.py), so the model cannot misuse them.
TOOLS: dict[str, Tool] = {
    "search_restaurants": Tool(
        "Find restaurants for the customer. Only restaurants with a dish they may order are listed. "
        "Closed ones show is_open false and cannot take orders.",
        SearchArgs,
        lambda session, user, args: search.search_restaurants(session, user, **args),
    ),
    "get_menu": Tool(
        "Dishes of one restaurant that the customer may order, plus how many were hidden and why.",
        MenuArgs,
        lambda session, user, args: search.get_menu(session, user, args["restaurant_id"]),
    ),
    "add_to_cart": Tool(
        "Add a dish to the cart, or remove it with quantity 0. A cart holds one restaurant only.",
        AddArgs,
        lambda session, user, args: cart.add_to_cart(
            session, user, args["restaurant_id"], args["dish_id"], args["quantity"]
        ),
    ),
    "view_cart": Tool(
        "The current cart: items, subtotal, restaurant and ETA.",
        NoArgs,
        lambda session, user, args: cart.view_cart(session, user),
    ),
    "preview_order": Tool(
        "Price the cart and prepare it for confirmation. Does not place an order. "
        "Show the result to the customer and ask them to confirm.",
        NoArgs,
        lambda session, user, args: confirmations.preview_order(
            session, user, args.get("acknowledge_total")
        ),
    ),
    "place_order": Tool(
        "Place the order the customer just confirmed. Takes no arguments. "
        "Only call it after the customer said yes to a preview you showed.",
        NoArgs,
        lambda session, user, args: confirmations.place_order(session, user, args["confirmation_id"]),
    ),
    "track_order": Tool(
        "Status and history of one of the customer's orders.",
        OrderArgs,
        lambda session, user, args: orders.track_order(session, user, args["order_id"]),
    ),
    "cancel_order": Tool(
        "Cancel an order. Only possible while it is PLACED or ACCEPTED.",
        OrderArgs,
        lambda session, user, args: orders.cancel_order(session, user, args["order_id"]),
    ),
}


def _simplify(schema):
    """Plain JSON Schema that every provider accepts: no titles or defaults, and an optional
    field is just its type."""
    if isinstance(schema, dict):
        schema = {k: _simplify(v) for k, v in schema.items() if k not in ("title", "default")}
        options = [o for o in schema.get("anyOf", []) if o.get("type") != "null"]
        if len(options) == 1:
            schema.pop("anyOf")
            schema.update(options[0])
        return schema
    if isinstance(schema, list):
        return [_simplify(item) for item in schema]
    return schema


def model_tool_specs() -> list[dict]:
    """The tools in the OpenAI function-calling format."""
    specs = []
    for name, tool in TOOLS.items():
        function = {"name": name, "description": tool.description}
        if tool.args_model.model_fields:  # some providers reject an empty parameter list
            function["parameters"] = _simplify(tool.args_model.model_json_schema())
        specs.append({"type": "function", "function": function})
    return specs


def parse_args(name: str, raw: str | None) -> dict:
    """Validate the JSON arguments the model wrote. Raises ValueError with a readable message."""
    try:
        data = json.loads(raw) if raw and raw.strip() else {}
    except json.JSONDecodeError:
        raise ValueError("arguments must be a JSON object")
    if not isinstance(data, dict):
        raise ValueError("arguments must be a JSON object")
    try:
        return TOOLS[name].args_model.model_validate(data).model_dump()
    except ValidationError as error:
        raise ValueError("; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in error.errors()))


HIDDEN_ARGS = {"confirmation_id"}  # a secret handle: never shown in the trace or written to a log


def summarize_args(args: dict) -> str:
    """A short line for the trace, e.g. 'cuisine=South Indian, max_price=300'."""
    parts = [
        f"{key}={str(value)[:40]}"
        for key, value in args.items()
        if value not in (None, False) and key not in HIDDEN_ARGS
    ]
    return ", ".join(parts)


@dataclass
class ToolOutcome:
    ok: bool
    data: dict  # what the model sees
    summary: str  # one line for the trace and the log
    result: BaseModel | None = None  # the raw service result, for the agent's own bookkeeping


def _summary(result: BaseModel) -> str:
    if isinstance(result, SearchResults):
        return f"{len(result.restaurants)} restaurants"
    if isinstance(result, Menu):
        return f"{len(result.dishes)} dishes shown, {result.hidden_count} hidden"
    if isinstance(result, CartView):
        return f"cart: {sum(i.quantity for i in result.items)} items, Rs {result.subtotal}"
    if isinstance(result, OrderPreview):
        flag = ", needs budget confirmation" if result.requires_budget_confirmation else ""
        return f"preview: total Rs {result.total}, ETA {result.eta_minutes} min{flag}"
    if isinstance(result, (OrderPlaced, OrderCancelled, OrderTracking)):
        return f"order {result.order_id} {result.status}"
    return "ok"


def run_service(user_id: int, name: str, args: dict) -> ToolOutcome:
    """Run one tool as one user, in its own short database session."""
    with db.SessionLocal() as session:
        user = session.get(User, user_id)
        try:
            result = TOOLS[name].handler(session, user, args)
        except CommerceError as error:
            return ToolOutcome(False, {"error": str(error)}, f"refused: {str(error)[:160]}")
        except Exception:
            logger.exception("Genie tool %s failed", name)
            return ToolOutcome(False, {"error": "Internal error"}, "internal error")
    return ToolOutcome(True, for_model(result), _summary(result), result)
