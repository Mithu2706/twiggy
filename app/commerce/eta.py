"""Delivery time estimates.

eta_minutes = prep_minutes_of_the_slowest_dish + travel_minutes, where
travel_minutes = haversine_km(restaurant, user) / 20 km/h * 60, rounded up.
"""

import math

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Profile, Restaurant

EARTH_RADIUS_KM = 6371.0
SPEED_KMH = 20


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Straight-line distance between two points on the Earth."""
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    d_phi = phi2 - phi1
    d_lambda = math.radians(lng2 - lng1)
    a = math.sin(d_phi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(math.sqrt(a))


def user_location(session: Session, profile: Profile) -> tuple[float, float] | None:
    """The profile's coordinates, or the middle of the profile's city if it has none."""
    if profile.lat is not None and profile.lng is not None:
        return profile.lat, profile.lng
    if not profile.city:
        return None
    lat, lng = session.execute(
        select(func.avg(Restaurant.lat), func.avg(Restaurant.lng)).where(
            func.lower(Restaurant.city) == profile.city.strip().lower()
        )
    ).one()
    return (lat, lng) if lat is not None else None


def travel_minutes(restaurant: Restaurant, location: tuple[float, float]) -> int:
    km = haversine_km(restaurant.lat, restaurant.lng, *location)
    return math.ceil(km / SPEED_KMH * 60)


def eta_minutes(slowest_prep_minutes: int, restaurant: Restaurant, location: tuple[float, float]) -> int:
    return slowest_prep_minutes + travel_minutes(restaurant, location)
