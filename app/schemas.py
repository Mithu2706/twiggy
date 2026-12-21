"""Pydantic models for request bodies, responses and MCP tool results."""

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
