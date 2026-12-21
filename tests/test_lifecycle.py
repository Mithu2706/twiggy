"""Order lifecycle: valid steps work, invalid ones are rejected, events are written."""

import pytest

from app import confirmations
from app.commerce import CommerceError, NotFoundError, cart, orders
from app.models import OrderStatus
from tests.conftest import OPEN_ID


@pytest.fixture
def order_id(session, user):
    cart.add_to_cart(session, user, OPEN_ID, "D9001", 1)
    cart.add_to_cart(session, user, OPEN_ID, "D9002", 2)
    preview = confirmations.preview_order(session, user)
    return confirmations.place_order(session, user, preview.confirmation_id).order_id


def statuses(session, user, order_id):
    return [event.status for event in orders.track_order(session, user, order_id).events]


def test_full_sequence_writes_one_event_per_step(session, user, order_id):
    for expected in ["ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]:
        assert orders.tick(session, order_id).status == expected

    assert statuses(session, user, order_id) == [
        "PLACED",
        "ACCEPTED",
        "PREPARING",
        "OUT_FOR_DELIVERY",
        "DELIVERED",
    ]


def test_eta_is_slowest_dish_plus_travel(session, user, order_id):
    # 2.22 km at 20 km/h is 6.7 minutes, rounded up to 7. The slowest dish takes 25.
    assert orders.track_order(session, user, order_id).eta_minutes == 25 + 7


def test_skipping_a_step_is_rejected(session, user, order_id):
    order = orders.get_own_order(session, user, order_id)
    with pytest.raises(CommerceError):
        orders.transition(session, order, OrderStatus.DELIVERED)
    assert statuses(session, user, order_id) == ["PLACED"]


def test_delivered_order_cannot_advance_or_cancel(session, user, order_id):
    for _ in range(4):
        orders.tick(session, order_id)
    with pytest.raises(CommerceError):
        orders.tick(session, order_id)
    with pytest.raises(CommerceError):
        orders.cancel_order(session, user, order_id)


@pytest.mark.parametrize("ticks", [0, 1])
def test_cancel_allowed_while_placed_or_accepted(session, user, order_id, ticks):
    for _ in range(ticks):
        orders.tick(session, order_id)
    assert orders.cancel_order(session, user, order_id).status == "CANCELLED"
    assert statuses(session, user, order_id)[-1] == "CANCELLED"
    with pytest.raises(CommerceError):
        orders.tick(session, order_id)


def test_cancel_refused_once_preparing(session, user, order_id):
    orders.tick(session, order_id)
    orders.tick(session, order_id)
    with pytest.raises(CommerceError):
        orders.cancel_order(session, user, order_id)
    assert orders.track_order(session, user, order_id).status == "PREPARING"


def test_another_user_cannot_see_or_cancel_the_order(session, make_user, order_id):
    stranger = make_user("b@eval.twiggy.test")
    with pytest.raises(NotFoundError):
        orders.track_order(session, stranger, order_id)
    with pytest.raises(NotFoundError):
        orders.cancel_order(session, stranger, order_id)
