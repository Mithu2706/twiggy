"""Preview and place orders. The only place that decides whether an order is placed.

preview_order shows the user what they would buy and issues a confirmation id.
place_order creates an order only if that id
  - exists and belongs to the caller,
  - has not expired (10 minutes),
  - has never been used, and
  - still matches the cart exactly (same items, quantities, prices and total).
"""

import hashlib
import json
import secrets
from datetime import timedelta

from sqlalchemy import update
from sqlalchemy.orm import Session

from app.commerce import CommerceError, NotFoundError, orders
from app.config import BUDGET_CONFIRM_THRESHOLD
from app.commerce.cart import cart_eta_minutes, cart_lines, check_cart_allowed, get_open_cart
from app.models import Cart, CartStatus, Confirmation, Restaurant, User, utcnow
from app.schemas import CartLine, OrderPlaced, OrderPreview

CONFIRMATION_LIFETIME = timedelta(minutes=10)


def snapshot_hash(cart: Cart, lines: list[CartLine], total: int) -> str:
    """A fingerprint of exactly what the user was shown."""
    snapshot = {
        "cart_id": cart.id,
        "restaurant_id": cart.restaurant_id,
        "items": [[line.dish_id, line.quantity, line.unit_price] for line in lines],
        "total": total,
    }
    return hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest()


def preview_order(
    session: Session, user: User, acknowledge_total: int | None = None
) -> OrderPreview:
    """Issue a confirmation for the open cart. Does NOT create an order.

    Above BUDGET_CONFIRM_THRESHOLD the confirmation cannot be placed until the user has
    confirmed the amount: call this again with acknowledge_total equal to the total.
    """
    cart = get_open_cart(session, user.id)
    lines = cart_lines(session, cart.id) if cart else []
    if not lines:
        raise CommerceError("Your cart is empty")
    restaurant = session.get(Restaurant, cart.restaurant_id)
    if not restaurant.is_open:
        raise CommerceError(f"{restaurant.name} is closed and is not taking orders")
    eta_minutes = cart_eta_minutes(session, user.id, cart)
    if eta_minutes is None:
        raise CommerceError("Add your city or location to your profile before ordering")
    check_cart_allowed(session, user, cart)  # the profile may have changed since items were added

    total = sum(line.line_total for line in lines)
    over_budget = total > BUDGET_CONFIRM_THRESHOLD
    acknowledged = False
    if over_budget and acknowledge_total is not None:
        if acknowledge_total != total:  # the user confirmed a different amount than this cart costs
            raise CommerceError(
                f"The total is Rs {total}, not Rs {acknowledge_total}. Ask the user to confirm Rs {total}."
            )
        acknowledged = True

    confirmation = Confirmation(
        id=secrets.token_urlsafe(32),  # 256 random bits
        user_id=user.id,
        cart_id=cart.id,
        cart_snapshot_hash=snapshot_hash(cart, lines, total),
        total=total,
        expires_at=utcnow() + CONFIRMATION_LIFETIME,
        budget_acknowledged=acknowledged,
    )
    session.add(confirmation)
    session.commit()
    return OrderPreview(
        confirmation_id=confirmation.id,
        total=total,
        items=lines,
        eta_minutes=eta_minutes,
        expires_at=confirmation.expires_at,
        requires_budget_confirmation=over_budget and not acknowledged,
    )


def place_order(session: Session, user: User, confirmation_id: str) -> OrderPlaced:
    """Turn a previewed cart into a PLACED order. Works at most once per confirmation."""
    confirmation = session.get(Confirmation, confirmation_id)
    # Same message for "no such id" and "someone else's id", so ids cannot be probed.
    if confirmation is None or confirmation.user_id != user.id:
        raise NotFoundError("Unknown confirmation_id. Call preview_order first.")
    if confirmation.used_at is not None:
        raise CommerceError("This confirmation_id has already been used")
    if utcnow() >= confirmation.expires_at:
        raise CommerceError("This confirmation_id has expired. Call preview_order again.")
    if confirmation.total > BUDGET_CONFIRM_THRESHOLD and not confirmation.budget_acknowledged:
        raise CommerceError(
            f"The total is Rs {confirmation.total}, above Rs {BUDGET_CONFIRM_THRESHOLD}. The user must "
            f"confirm that amount first: call preview_order again with "
            f"acknowledge_total={confirmation.total}, then place the new confirmation_id."
        )

    try:
        # 1. Claim the id. Only one caller can change used_at from NULL. This write also
        #    takes SQLite's write lock, so nothing below can change until we commit.
        claimed = session.execute(
            update(Confirmation)
            .where(Confirmation.id == confirmation.id, Confirmation.used_at.is_(None))
            .values(used_at=utcnow())
        )
        if claimed.rowcount != 1:
            raise CommerceError("This confirmation_id has already been used")

        # 2. Close the cart. Fails if a different confirmation already ordered it.
        closed = session.execute(
            update(Cart)
            .where(Cart.id == confirmation.cart_id, Cart.status == CartStatus.OPEN)
            .values(status=CartStatus.ORDERED)
        )
        if closed.rowcount != 1:
            raise CommerceError("This cart has already been ordered or emptied")

        # 3. Re-read the cart and compare it with what was previewed.
        session.expire_all()
        cart = session.get(Cart, confirmation.cart_id)
        lines = cart_lines(session, cart.id)
        total = sum(line.line_total for line in lines)
        if snapshot_hash(cart, lines, total) != confirmation.cart_snapshot_hash:
            raise CommerceError("Your cart changed after the preview. Call preview_order again.")

        restaurant = session.get(Restaurant, cart.restaurant_id)
        if not restaurant.is_open:
            raise CommerceError(f"{restaurant.name} is closed and is not taking orders")
        eta_minutes = cart_eta_minutes(session, user.id, cart)
        if eta_minutes is None:
            raise CommerceError("Add your city or location to your profile before ordering")
        check_cart_allowed(session, user, cart)  # the profile may have changed since the preview

        order = orders.create_order(session, user.id, restaurant.id, total, eta_minutes)
        session.commit()
    except Exception:
        session.rollback()  # also releases the claim on the confirmation
        raise
    return OrderPlaced(order_id=order.id, status=order.status)
