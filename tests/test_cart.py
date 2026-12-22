"""Cart editing: quantity 0 removes a dish, and an emptied cart frees the user to switch."""

import pytest

from app.commerce import CommerceError, cart
from app.models import Cart, CartStatus, Restaurant
from tests.conftest import OPEN_ID, OTHER_OPEN_ID


def quantities(session, user) -> dict[str, int]:
    return {line.dish_id: line.quantity for line in cart.view_cart(session, user).items}


def test_quantity_zero_removes_only_that_dish(session, user):
    cart.add_to_cart(session, user, OPEN_ID, "D9001", 2)
    cart.add_to_cart(session, user, OPEN_ID, "D9002", 1)

    view = cart.add_to_cart(session, user, OPEN_ID, "D9001", 0)

    assert quantities(session, user) == {"D9002": 1}
    assert view.subtotal == 150
    assert view.restaurant.id == OPEN_ID  # one dish is left, so the cart stays


def test_removing_the_last_dish_clears_the_cart(session, user):
    cart.add_to_cart(session, user, OPEN_ID, "D9001", 1)

    view = cart.add_to_cart(session, user, OPEN_ID, "D9001", 0)

    assert view.restaurant is None and view.items == [] and view.subtotal == 0
    assert cart.get_open_cart(session, user.id) is None


@pytest.mark.parametrize("quantity", [-1, 21, 100])
def test_negative_or_too_large_quantity_is_refused(session, user, quantity):
    with pytest.raises(CommerceError, match="between 0 and 20"):
        cart.add_to_cart(session, user, OPEN_ID, "D9001", quantity)
    assert cart.view_cart(session, user).items == []


def test_removing_a_dish_that_is_not_in_the_cart_is_refused(session, user):
    cart.add_to_cart(session, user, OPEN_ID, "D9001", 1)

    with pytest.raises(CommerceError, match="not in your cart"):
        cart.add_to_cart(session, user, OPEN_ID, "D9002", 0)
    with pytest.raises(CommerceError, match="not in your cart"):
        cart.add_to_cart(session, user, OTHER_OPEN_ID, "D9201", 0)
    assert quantities(session, user) == {"D9001": 1}


def test_removing_from_an_empty_cart_is_refused(session, user):
    with pytest.raises(CommerceError, match="not in your cart"):
        cart.add_to_cart(session, user, OPEN_ID, "D9001", 0)


def test_switching_restaurants_with_an_item_in_the_cart_is_refused(session, user):
    cart.add_to_cart(session, user, OPEN_ID, "D9001", 1)

    with pytest.raises(CommerceError, match="one restaurant only"):
        cart.add_to_cart(session, user, OTHER_OPEN_ID, "D9201", 1)
    assert quantities(session, user) == {"D9001": 1}


def test_switching_restaurants_works_after_clearing(session, user):
    cart.add_to_cart(session, user, OPEN_ID, "D9001", 1)
    cart.add_to_cart(session, user, OPEN_ID, "D9001", 0)

    view = cart.add_to_cart(session, user, OTHER_OPEN_ID, "D9201", 2)

    assert view.restaurant.id == OTHER_OPEN_ID
    assert quantities(session, user) == {"D9201": 2}


def test_a_cart_can_be_emptied_after_its_restaurant_closes(session, user):
    cart.add_to_cart(session, user, OPEN_ID, "D9001", 1)
    session.get(Restaurant, OPEN_ID).is_open = False
    session.commit()

    cart.add_to_cart(session, user, OPEN_ID, "D9001", 0)

    assert cart.get_open_cart(session, user.id) is None


def test_the_cleared_cart_is_kept_for_the_record(session, user):
    cart.add_to_cart(session, user, OPEN_ID, "D9001", 1)
    cart_id = cart.get_open_cart(session, user.id).id
    cart.add_to_cart(session, user, OPEN_ID, "D9001", 0)

    assert session.get(Cart, cart_id).status == CartStatus.CLEARED
