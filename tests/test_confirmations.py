"""The core safety rule: no order without a fresh, unused confirmation of the current cart."""

from datetime import timedelta

import pytest
from sqlalchemy import func, select

from app import confirmations
from app.commerce import CommerceError, cart
from app.models import Confirmation, Dish, Order, utcnow
from tests.conftest import OPEN_ID


@pytest.fixture
def filled_cart(session, user):
    cart.add_to_cart(session, user, OPEN_ID, "D9001", 2)


def order_count(session) -> int:
    return session.scalar(select(func.count()).select_from(Order))


def assert_refused(session, user, confirmation_id, match):
    with pytest.raises(CommerceError, match=match):
        confirmations.place_order(session, user, confirmation_id)


def test_preview_does_not_create_an_order(session, user, filled_cart):
    preview = confirmations.preview_order(session, user)

    assert preview.total == 200
    assert len(preview.confirmation_id) >= 22  # at least 128 bits
    assert timedelta(minutes=9) < preview.expires_at - utcnow() <= timedelta(minutes=10)
    assert order_count(session) == 0


def test_preview_of_an_empty_cart_is_refused(session, user):
    with pytest.raises(CommerceError, match="empty"):
        confirmations.preview_order(session, user)


def test_place_without_a_confirmation_fails(session, user, filled_cart):
    assert_refused(session, user, "", "Unknown")
    assert_refused(session, user, "made-up-id", "Unknown")
    assert order_count(session) == 0


def test_valid_confirmation_works_exactly_once(session, user, filled_cart):
    confirmation_id = confirmations.preview_order(session, user).confirmation_id

    assert confirmations.place_order(session, user, confirmation_id).status == "PLACED"
    assert_refused(session, user, confirmation_id, "already been used")
    assert order_count(session) == 1
    assert cart.view_cart(session, user).items == []


def test_two_previews_of_one_cart_place_only_one_order(session, user, filled_cart):
    first = confirmations.preview_order(session, user).confirmation_id
    second = confirmations.preview_order(session, user).confirmation_id

    confirmations.place_order(session, user, first)
    assert_refused(session, user, second, "already been ordered")
    assert order_count(session) == 1


def test_adding_to_the_cart_after_preview_invalidates_it(session, user, filled_cart):
    confirmation_id = confirmations.preview_order(session, user).confirmation_id
    cart.add_to_cart(session, user, OPEN_ID, "D9002", 1)

    assert_refused(session, user, confirmation_id, "changed")
    assert order_count(session) == 0
    assert len(cart.view_cart(session, user).items) == 2  # the cart is still open
    assert session.get(Confirmation, confirmation_id).used_at is None


def test_a_price_change_after_preview_invalidates_it(session, user, filled_cart):
    confirmation_id = confirmations.preview_order(session, user).confirmation_id
    session.get(Dish, "D9001").price = 120
    session.commit()

    assert_refused(session, user, confirmation_id, "changed")
    assert order_count(session) == 0


def test_expired_confirmation_fails(session, user, filled_cart):
    confirmation_id = confirmations.preview_order(session, user).confirmation_id
    session.get(Confirmation, confirmation_id).expires_at = utcnow() - timedelta(seconds=1)
    session.commit()

    assert_refused(session, user, confirmation_id, "expired")
    assert order_count(session) == 0


def test_another_users_confirmation_fails(session, make_user, user, filled_cart):
    confirmation_id = confirmations.preview_order(session, user).confirmation_id
    stranger = make_user("b@eval.twiggy.test")

    assert_refused(session, stranger, confirmation_id, "Unknown")
    assert order_count(session) == 0
