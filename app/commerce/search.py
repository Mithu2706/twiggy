"""Restaurant search and menus."""

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.commerce import NotFoundError, eta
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
    profile = session.get(Profile, user.id)
    city = city or profile.city

    query = select(Restaurant)
    if city:
        query = query.where(func.lower(Restaurant.city) == city.strip().lower())
    if cuisine:
        query = query.where(func.lower(Restaurant.cuisine) == cuisine.strip().lower())
    if min_rating is not None:
        query = query.where(Restaurant.rating >= min_rating)
    if veg_only or max_price is not None:
        # Keep restaurants with at least one dish that satisfies both filters together.
        matching_dish = select(Dish.id).where(Dish.restaurant_id == Restaurant.id)
        if veg_only:
            matching_dish = matching_dish.where(Dish.veg_type == "veg")
        if max_price is not None:
            matching_dish = matching_dish.where(Dish.price <= max_price)
        query = query.where(matching_dish.exists())
    # Closed restaurants are listed too (marked is_open false), after the open ones.
    query = query.order_by(Restaurant.is_open.desc(), Restaurant.rating.desc(), Restaurant.id)

    location = eta.user_location(session, profile)
    slowest_prep = dict(
        session.execute(
            select(Dish.restaurant_id, func.max(Dish.prep_minutes)).group_by(Dish.restaurant_id)
        ).all()
    )

    results = []
    for restaurant in session.scalars(query):
        travel = eta.travel_minutes(restaurant, location) if location else None
        prep = slowest_prep.get(restaurant.id)
        results.append(
            RestaurantSummary(
                id=restaurant.id,
                name=restaurant.name,
                cuisine=restaurant.cuisine,
                rating=restaurant.rating,
                is_open=restaurant.is_open,
                price_band=restaurant.price_band,
                travel_minutes=travel,
                eta_minutes=prep + travel if prep is not None and travel is not None else None,
            )
        )
    return SearchResults(restaurants=results)


def get_menu(session: Session, restaurant_id: str) -> Menu:
    if session.get(Restaurant, restaurant_id) is None:
        raise NotFoundError(f"No restaurant with id {restaurant_id}")
    dishes = session.scalars(
        select(Dish).where(Dish.restaurant_id == restaurant_id).order_by(Dish.id)
    )
    return Menu(
        restaurant_id=restaurant_id,
        dishes=[DishSummary.model_validate(dish, from_attributes=True) for dish in dishes],
    )
