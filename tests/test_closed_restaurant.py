"""A closed restaurant never takes orders."""

import pytest

from app import confirmations
from app.commerce import CommerceError, cart, search
from app.models import Restaurant
from tests.conftest import CLOSED_ID, OPEN_ID, OTHER_OPEN_ID


def close(session, restaurant_id):
    session.get(Restaurant, restaurant_id).is_open = False
    session.commit()


def test_add_to_cart_refuses_a_closed_restaurant(session, user):
    with pytest.raises(CommerceError, match="closed"):
        cart.add_to_cart(session, user, CLOSED_ID, "D9101", 1)
    assert cart.view_cart(session, user).items == []


def test_preview_refuses_a_restaurant_that_closed_after_adding(session, user):
    cart.add_to_cart(session, user, OPEN_ID, "D9001", 1)
    close(session, OPEN_ID)

    with pytest.raises(CommerceError, match="closed"):
        confirmations.preview_order(session, user)


def test_place_refuses_a_restaurant_that_closed_after_preview(session, user):
    cart.add_to_cart(session, user, OPEN_ID, "D9001", 1)
    confirmation_id = confirmations.preview_order(session, user).confirmation_id
    close(session, OPEN_ID)

    with pytest.raises(CommerceError, match="closed"):
        confirmations.place_order(session, user, confirmation_id)


def test_search_lists_closed_restaurants_as_closed(session, user):
    results = search.search_restaurants(session, user).restaurants
    assert {r.id: r.is_open for r in results} == {OPEN_ID: True, CLOSED_ID: False, OTHER_OPEN_ID: True}
