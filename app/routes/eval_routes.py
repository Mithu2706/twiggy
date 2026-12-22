"""Helpers for automated evaluation and local development."""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app import auth
from app.commerce import orders
from app.db import get_db
from app.models import User
from app.schemas import EvalTokenRequest, TokenResponse

router = APIRouter(prefix="/api")

# This endpoint is open by design (the brief requires it), so each address is limited.
# The limit is generous: an eval run of every intent in intents.json stays far below it.
EVAL_TOKENS_PER_MINUTE = 60


@router.post("/eval/token", response_model=TokenResponse)
def create_eval_token(request: Request, body: EvalTokenRequest, session: Session = Depends(get_db)):
    """Create a fresh user with the given profile and return their token."""
    caller = request.client.host if request.client else "unknown"
    if not request.app.state.eval_limiter.allow(caller):
        raise HTTPException(429, "Too many eval tokens from this address. Wait a minute and try again.")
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
    orders.get_own_order(session, user, order_id)
    order = orders.tick(session, order_id)
    return {"order_id": order.id, "status": order.status}
