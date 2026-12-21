"""Helpers for automated evaluation and local development."""

import uuid

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app import auth
from app.commerce import NotFoundError, orders
from app.db import get_db
from app.models import Order, User
from app.schemas import EvalTokenRequest, TokenResponse

router = APIRouter(prefix="/api")

# TODO(Day 2): the eval script runs intents.json end to end using this endpoint.
# TODO(Day 2, deployment): this endpoint is open by design (the brief requires it);
# add rate limiting before putting it on the internet.


@router.post("/eval/token", response_model=TokenResponse)
def create_eval_token(body: EvalTokenRequest, session: Session = Depends(get_db)):
    """Create a fresh user with the given profile and return their token."""
    user = auth.create_user(
        session,
        email=f"eval-{uuid.uuid4().hex}@eval.twiggy.test",
        password_hash=auth.NO_PASSWORD,
        diet=body.diet,
        allergens=body.allergens,
        city=body.city.strip(),
        default_budget=body.budget,
    )
    token = auth.issue_token(session, user)
    session.commit()
    return TokenResponse(token=token)


@router.post("/dev/tick/{order_id}")
def dev_tick(
    order_id: int,
    user: User = Depends(auth.current_user),
    session: Session = Depends(get_db),
):
    """DEV ONLY: stand in for the kitchen and rider by advancing your order one step."""
    order = session.get(Order, order_id)
    if order is None or order.user_id != user.id:
        raise NotFoundError("Order not found")
    order = orders.tick(session, order_id)
    return {"order_id": order.id, "status": order.status}
