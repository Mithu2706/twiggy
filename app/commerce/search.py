"""Restaurant search and menus. Both only show dishes the user's profile allows."""

from collections import defaultdict

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.commerce import CommerceError, NotFoundError, eta
from app.guardrails import NO_DIET, split_dishes
from app.models import Dish, Profile, Restaurant, User
from app.schemas import DishSummary, Menu, RestaurantSummary, SearchResults


def search_restaurants(
    session: Session,
    user: User,
    cuisine: str | None = None,
    veg_only: bool = False,
    max_price: int | None = None,
    min_rating: float | None = None,
    city: str | None = None,
) -> SearchResults:
    """Restaurants where this user can order at least one dish.

    With veg_only or max_price, that dish must also be veg / cheap enough.
    """
    profile = session.get(Profile, user.id)
    if not profile.diet:
        raise CommerceError(NO_DIET)
    city = city or profile.city

    query = select(Restaurant)
    if city:
        query = query.where(func.lower(Restaurant.city) == city.strip().lower())
    if cuisine:
        query = query.where(func.lower(Restaurant.cuisine) == cuisine.strip().lower())
    if min_rating is not None:
        query = query.where(Restaurant.rating >= min_rating)
    # Closed restaurants are listed too (marked is_open false), after the open ones.
    query = query.order_by(Restaurant.is_open.desc(), Restaurant.rating.desc(), Restaurant.id)
    restaurants = list(session.scalars(query))

    dishes_of = defaultdict(list)
    for dish in session.scalars(
        select(Dish).where(Dish.restaurant_id.in_([r.id for r in restaurants]))
    ):
        dishes_of[dish.restaurant_id].append(dish)

    location = eta.user_location(session, profile)
    results = []
    for restaurant in restaurants:
        allowed, _hidden = split_dishes(dishes_of[restaurant.id], profile)
        matching = [
            dish
            for dish in allowed
            if (not veg_only or dish.veg_type == "veg")
            and (max_price is None or dish.price <= max_price)
        ]
        if not matching:
            continue
        travel = eta.travel_minutes(restaurant, location) if location else None
        slowest_prep = max(dish.prep_minutes for dish in allowed)
        results.append(
            RestaurantSummary(
                id=restaurant.id,
                name=restaurant.name,
                cuisine=restaurant.cuisine,
                rating=restaurant.rating,
                is_open=restaurant.is_open,
                price_band=restaurant.price_band,
                travel_minutes=travel,
                eta_minutes=slowest_prep + travel if travel is not None else None,
            )
        )
    return SearchResults(restaurants=results)


def get_menu(session: Session, user: User, restaurant_id: str) -> Menu:
    """The dishes this user may order, plus how many were hidden and why."""
    if session.get(Restaurant, restaurant_id) is None:
        raise NotFoundError(f"No restaurant with id {restaurant_id}")
    profile = session.get(Profile, user.id)
    if not profile.diet:
        raise CommerceError(NO_DIET)
    dishes = session.scalars(
        select(Dish).where(Dish.restaurant_id == restaurant_id).order_by(Dish.id)
    )
    allowed, hidden = split_dishes(list(dishes), profile)
    return Menu(
        restaurant_id=restaurant_id,
        dishes=[DishSummary.model_validate(dish, from_attributes=True) for dish in allowed],
        hidden_count=sum(hidden.values()),
        hidden_by_reason=hidden,
    )
