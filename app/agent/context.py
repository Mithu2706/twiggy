"""Everything the model is allowed to see. Anything not listed here never reaches it.

Restaurant descriptions are untrusted (the dataset hides prompt injections in them), so no
view below has a description field. Names are passed through sanitize_text as a second layer.
The confirmation id is left out too: the agent code holds it, so the model cannot pass a wrong one.
"""

from pydantic import BaseModel

from app.config import BUDGET_CONFIRM_THRESHOLD
from app.guardrails import sanitize_text
from app.schemas import (
    CartView,
    Menu,
    OrderCancelled,
    OrderPlaced,
    OrderPreview,
    OrderTracking,
    SearchResults,
)

RESTAURANT_FIELDS = (
    "id", "name", "cuisine", "rating", "is_open", "price_band", "eta_minutes", "travel_minutes",
)
DISH_FIELDS = (
    "id", "name", "veg_type", "jain_friendly", "spice_level", "allergens", "price", "prep_minutes",
)
LINE_FIELDS = ("dish_id", "name", "quantity", "unit_price", "line_total")


def _pick(source, fields: tuple[str, ...]) -> dict:
    """Copy only the listed fields. A name that reads like an instruction is dropped."""
    view = {}
    for field in fields:
        if hasattr(source, field):
            value = getattr(source, field)
            if field == "name":
                value = sanitize_text(value) or "(name hidden)"
            view[field] = value
    return view


def restaurant_for_model(restaurant) -> dict:
    """Takes a RestaurantSummary or a Restaurant row; only the listed fields come out."""
    return _pick(restaurant, RESTAURANT_FIELDS)


def dish_for_model(dish) -> dict:
    return _pick(dish, DISH_FIELDS)


def cart_for_model(cart: CartView) -> dict:
    return {
        "restaurant": _pick(cart.restaurant, ("id", "name", "is_open")) if cart.restaurant else None,
        "items": [_pick(line, LINE_FIELDS) for line in cart.items],
        "subtotal": cart.subtotal,
        "eta_minutes": cart.eta_minutes,
    }


def preview_for_model(preview: OrderPreview) -> dict:
    return {
        "items": [_pick(line, LINE_FIELDS) for line in preview.items],
        "total": preview.total,
        "eta_minutes": preview.eta_minutes,
        "requires_budget_confirmation": preview.requires_budget_confirmation,
        "budget_threshold": BUDGET_CONFIRM_THRESHOLD,
    }


def for_model(result: BaseModel) -> dict:
    """Turn a service result into what the model sees. Unknown types are refused on purpose."""
    if isinstance(result, SearchResults):
        return {"restaurants": [restaurant_for_model(r) for r in result.restaurants]}
    if isinstance(result, Menu):
        return {
            "restaurant_id": result.restaurant_id,
            "dishes": [dish_for_model(d) for d in result.dishes],
            "hidden_count": result.hidden_count,
            "hidden_by_reason": result.hidden_by_reason,
        }
    if isinstance(result, CartView):
        return cart_for_model(result)
    if isinstance(result, OrderPreview):
        return preview_for_model(result)
    if isinstance(result, (OrderPlaced, OrderCancelled)):
        return {"order_id": result.order_id, "status": result.status}
    if isinstance(result, OrderTracking):
        return {
            "order_id": result.order_id,
            "status": result.status,
            "total": result.total,
            "eta_minutes": result.eta_minutes,
            "events": [{"status": e.status, "at": e.at.isoformat()} for e in result.events],
        }
    raise TypeError(f"No model view for {type(result).__name__}. Add one here on purpose.")
