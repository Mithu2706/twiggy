"""Pydantic models for request bodies, responses and MCP tool results."""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, EmailStr, Field

Diet = Literal["veg", "jain", "eggetarian", "nonveg"]


def _clean_allergens(values: list[str]) -> list[str]:
    """Lower-case, trim and de-duplicate, so "Peanut " and "peanut" are the same."""
    return sorted({value.strip().lower() for value in values if value.strip()})


Allergens = Annotated[
    list[Annotated[str, Field(max_length=50)]],
    Field(max_length=30),
    AfterValidator(_clean_allergens),
]


# --- auth and profile ---


class SignupRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(max_length=128)


class TokenResponse(BaseModel):
    token: str


class ProfileData(BaseModel):
    """A user's profile. On PUT, only the fields you send are changed."""

    diet: Diet | None = None
    allergens: Allergens = []
    city: str | None = Field(None, max_length=100)
    address_text: str | None = Field(None, max_length=500)
    lat: float | None = Field(None, ge=-90, le=90)
    lng: float | None = Field(None, ge=-180, le=180)
    default_budget: int | None = Field(None, gt=0)


class EvalTokenRequest(BaseModel):
    diet: Diet
    allergens: Allergens  # required: leaving it out must not mean "no allergies"
    city: str = Field(min_length=1, max_length=100)
    budget: int = Field(500, gt=0)


# --- search and menus ---
# Restaurant descriptions are deliberately absent: they are untrusted text.


class RestaurantSummary(BaseModel):
    id: str
    name: str
    cuisine: str
    rating: float
    is_open: bool
    price_band: int
    eta_minutes: int | None = Field(description="Upper bound: assumes the slowest dish on the menu")
    travel_minutes: int | None = Field(description="Add a dish's prep_minutes to get its own ETA")


class SearchResults(BaseModel):
    restaurants: list[RestaurantSummary]


class DishSummary(BaseModel):
    id: str
    name: str
    veg_type: Literal["veg", "egg", "nonveg"]
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    price: int = Field(description="Rupees")
    prep_minutes: int


class Menu(BaseModel):
    """Only dishes this user may order. The rest are counted, not listed."""

    restaurant_id: str
    dishes: list[DishSummary]
    hidden_count: int = Field(0, description="Dishes hidden by the user's diet or allergens")
    hidden_by_reason: dict[str, int] = Field(default_factory=dict)


# --- cart ---


class CartLine(BaseModel):
    dish_id: str
    name: str
    quantity: int
    unit_price: int
    line_total: int


class CartRestaurant(BaseModel):
    id: str
    name: str
    is_open: bool


class CartView(BaseModel):
    restaurant: CartRestaurant | None
    items: list[CartLine]
    subtotal: int
    eta_minutes: int | None


# --- orders ---


class OrderPreview(BaseModel):
    confirmation_id: str = Field(description="Pass to place_order only after the user says yes")
    total: int
    items: list[CartLine]
    eta_minutes: int
    expires_at: datetime
    requires_budget_confirmation: bool = Field(
        description="True when the total is above Rs 2000 and the user has not yet confirmed that "
        "amount. This confirmation_id cannot be placed. Ask the user to confirm the total, then call "
        "preview_order again with acknowledge_total set to it."
    )


class OrderPlaced(BaseModel):
    order_id: int
    status: str


class OrderEventOut(BaseModel):
    status: str
    at: datetime


class OrderTracking(BaseModel):
    order_id: int
    status: str
    total: int
    eta_minutes: int
    events: list[OrderEventOut]


class OrderCancelled(BaseModel):
    order_id: int
    status: str
