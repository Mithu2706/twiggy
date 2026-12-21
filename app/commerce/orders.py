"""Order lifecycle.

PLACED -> ACCEPTED -> PREPARING -> OUT_FOR_DELIVERY -> DELIVERED
PLACED or ACCEPTED -> CANCELLED

There is no real kitchen: tick() moves an order one step forward.
"""

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.commerce import CommerceError, NotFoundError
from app.models import Order, OrderEvent, OrderStatus, User, utcnow
from app.schemas import OrderCancelled, OrderEventOut, OrderTracking

# The step tick() takes from each status.
NEXT_STATUS = {
    OrderStatus.PLACED: OrderStatus.ACCEPTED,
    OrderStatus.ACCEPTED: OrderStatus.PREPARING,
    OrderStatus.PREPARING: OrderStatus.OUT_FOR_DELIVERY,
    OrderStatus.OUT_FOR_DELIVERY: OrderStatus.DELIVERED,
}
CANCELLABLE = {OrderStatus.PLACED, OrderStatus.ACCEPTED}


def is_valid_transition(current: str, new: str) -> bool:
    if new == OrderStatus.CANCELLED:
        return current in CANCELLABLE
    return NEXT_STATUS.get(current) == new


def create_order(
    session: Session, user_id: int, restaurant_id: str, total: int, eta_minutes: int
) -> Order:
    """A new PLACED order and its first event. The caller commits.

    Only app/confirmations.py may call this from application code.
    """
    order = Order(
        user_id=user_id,
        restaurant_id=restaurant_id,
        status=OrderStatus.PLACED,
        total=total,
        eta_minutes=eta_minutes,
    )
    session.add(order)
    session.flush()  # assigns order.id
    session.add(OrderEvent(order_id=order.id, status=OrderStatus.PLACED, at=order.placed_at))
    return order


def transition(session: Session, order: Order, new_status: OrderStatus) -> None:
    """Move an order to a new status and record the event. The caller commits."""
    current = order.status
    if not is_valid_transition(current, new_status):
        raise CommerceError(f"An order cannot go from {current} to {new_status}")
    now = utcnow()
    # Update only if the status is still what we read, so two requests cannot both move it.
    moved = session.execute(
        update(Order)
        .where(Order.id == order.id, Order.status == current)
        .values(status=new_status, updated_at=now)
    )
    if moved.rowcount != 1:
        raise CommerceError("The order changed while updating. Try again.")
    session.add(OrderEvent(order_id=order.id, status=new_status, at=now))


def get_own_order(session: Session, user: User, order_id: int) -> Order:
    """Someone else's order looks exactly like a missing one."""
    order = session.get(Order, order_id)
    if order is None or order.user_id != user.id:
        raise NotFoundError("Order not found")
    return order


def track_order(session: Session, user: User, order_id: int) -> OrderTracking:
    order = get_own_order(session, user, order_id)
    events = session.scalars(
        select(OrderEvent).where(OrderEvent.order_id == order.id).order_by(OrderEvent.id)
    )
    return OrderTracking(
        order_id=order.id,
        status=order.status,
        total=order.total,
        eta_minutes=order.eta_minutes,
        events=[OrderEventOut(status=event.status, at=event.at) for event in events],
    )


def cancel_order(session: Session, user: User, order_id: int) -> OrderCancelled:
    order = get_own_order(session, user, order_id)
    if order.status not in CANCELLABLE:
        raise CommerceError(
            f"This order is {order.status}. Only PLACED or ACCEPTED orders can be cancelled."
        )
    transition(session, order, OrderStatus.CANCELLED)
    session.commit()
    return OrderCancelled(order_id=order.id, status=order.status)


def tick(session: Session, order_id: int) -> Order:
    """Advance an order one step."""
    order = session.get(Order, order_id)
    if order is None:
        raise NotFoundError("Order not found")
    next_status = NEXT_STATUS.get(order.status)
    if next_status is None:
        raise CommerceError(f"The order is {order.status} and cannot advance")
    transition(session, order, next_status)
    session.commit()
    return order
