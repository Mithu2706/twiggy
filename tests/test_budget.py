"""Orders above Rs 2000 need the user to confirm the amount a second time."""

import sqlite3

import pytest
from sqlalchemy import func, inspect, select

from app import confirmations, db
from app.commerce import CommerceError, cart
from app.config import BUDGET_CONFIRM_THRESHOLD
from app.models import Confirmation, Order
from tests.conftest import OPEN_ID


def fill_cart(session, user, d9001=0, d9002=0, d9003=0):
    for dish_id, quantity in [("D9001", d9001), ("D9002", d9002), ("D9003", d9003)]:
        if quantity:
            cart.add_to_cart(session, user, OPEN_ID, dish_id, quantity)


def order_count(session) -> int:
    return session.scalar(select(func.count()).select_from(Order))


def test_the_threshold_is_two_thousand():
    assert BUDGET_CONFIRM_THRESHOLD == 2000


def test_below_the_threshold_places_without_a_second_confirmation(session, user):
    fill_cart(session, user, d9001=2)  # Rs 200

    preview = confirmations.preview_order(session, user)

    assert not preview.requires_budget_confirmation
    assert confirmations.place_order(session, user, preview.confirmation_id).status == "PLACED"


def test_exactly_the_threshold_still_places_normally(session, user):
    fill_cart(session, user, d9001=2, d9003=2)  # Rs 200 + Rs 1800 = Rs 2000

    preview = confirmations.preview_order(session, user)

    assert preview.total == 2000 and not preview.requires_budget_confirmation
    confirmations.place_order(session, user, preview.confirmation_id)


def test_above_the_threshold_cannot_be_placed_without_acknowledgement(session, user):
    fill_cart(session, user, d9003=3)  # Rs 2700

    preview = confirmations.preview_order(session, user)

    assert preview.total == 2700 and preview.requires_budget_confirmation
    with pytest.raises(CommerceError, match="confirm that amount"):
        confirmations.place_order(session, user, preview.confirmation_id)
    assert order_count(session) == 0
    assert session.get(Confirmation, preview.confirmation_id).used_at is None  # not consumed


def test_acknowledgement_flow_places_exactly_once(session, user):
    fill_cart(session, user, d9003=3)
    first = confirmations.preview_order(session, user)
    assert first.requires_budget_confirmation

    second = confirmations.preview_order(session, user, acknowledge_total=first.total)
    assert not second.requires_budget_confirmation
    assert second.confirmation_id != first.confirmation_id

    assert confirmations.place_order(session, user, second.confirmation_id).status == "PLACED"
    with pytest.raises(CommerceError, match="already been used"):
        confirmations.place_order(session, user, second.confirmation_id)
    assert order_count(session) == 1


def test_the_unacknowledged_id_stays_unplaceable_even_after_another_is_acknowledged(session, user):
    fill_cart(session, user, d9003=3)
    first = confirmations.preview_order(session, user)
    confirmations.preview_order(session, user, acknowledge_total=first.total)

    with pytest.raises(CommerceError, match="confirm that amount"):
        confirmations.place_order(session, user, first.confirmation_id)


def test_acknowledging_the_wrong_amount_is_refused(session, user):
    fill_cart(session, user, d9003=3)

    with pytest.raises(CommerceError, match="not Rs 2000"):
        confirmations.preview_order(session, user, acknowledge_total=2000)
    assert session.scalar(select(func.count()).select_from(Confirmation)) == 0


def test_an_acknowledgement_does_not_survive_a_cart_change(session, user):
    fill_cart(session, user, d9003=3)
    acknowledged = confirmations.preview_order(
        session, user, acknowledge_total=2700
    )
    cart.add_to_cart(session, user, OPEN_ID, "D9001", 1)  # total is now Rs 2800

    with pytest.raises(CommerceError, match="changed"):
        confirmations.place_order(session, user, acknowledged.confirmation_id)


def test_acknowledging_a_small_order_changes_nothing(session, user):
    fill_cart(session, user, d9001=1)

    preview = confirmations.preview_order(session, user, acknowledge_total=100)

    assert not preview.requires_budget_confirmation
    confirmations.place_order(session, user, preview.confirmation_id)


def test_init_db_adds_the_new_column_to_an_older_database(tmp_path):
    old = tmp_path / "old.db"
    with sqlite3.connect(old) as connection:  # the Day 1 shape of the table
        connection.execute(
            "CREATE TABLE confirmations (id VARCHAR PRIMARY KEY, user_id INTEGER, cart_id INTEGER, "
            "cart_snapshot_hash VARCHAR, total INTEGER, expires_at DATETIME, used_at DATETIME)"
        )
        connection.execute("INSERT INTO confirmations VALUES ('old', 1, 1, 'h', 100, NULL, NULL)")

    db.configure(str(old))
    db.init_db()

    columns = {c["name"] for c in inspect(db.engine).get_columns("confirmations")}
    assert "budget_acknowledged" in columns
    with db.SessionLocal() as session:
        assert session.get(Confirmation, "old").budget_acknowledged is False  # old rows default to no
    db.engine.dispose()
