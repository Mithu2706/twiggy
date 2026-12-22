"""The Genie chat endpoint: POST /api/chat streams the agent's work as Server-Sent Events."""

import json
import threading
import time
from collections import deque

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app import auth
from app.agent.genie import Genie
from app.agent.llm import LLM, OpenAICompatibleLLM
from app.commerce import cart
from app.db import get_db
from app.models import User
from app.schemas import CartView

router = APIRouter(prefix="/api")

MESSAGES_PER_MINUTE = 20  # per user: every message can cost several model calls
MAX_MESSAGE_LENGTH = 500


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=MAX_MESSAGE_LENGTH)
    session_id: str = Field("default", min_length=1, max_length=64)


class RateLimiter:
    """At most `limit` messages per user in any 60 seconds. In memory, so per server process."""

    def __init__(self, limit: int = MESSAGES_PER_MINUTE):
        self.limit = limit
        self._recent: dict[int, deque[float]] = {}
        self._lock = threading.Lock()

    def allow(self, user_id: int) -> bool:
        now = time.monotonic()
        with self._lock:
            recent = self._recent.setdefault(user_id, deque())
            while recent and now - recent[0] > 60:
                recent.popleft()
            if len(recent) >= self.limit:
                return False
            recent.append(now)
            return True


def get_llm() -> LLM | None:
    """The model behind the Genie. Tests replace this dependency with a fake."""
    return OpenAICompatibleLLM.from_env()


def server_sent(event: dict) -> str:
    return f"data: {json.dumps(event)}\n\n"


@router.post("/chat")
def chat(
    body: ChatRequest,
    request: Request,
    user: User = Depends(auth.current_user),
    llm: LLM | None = Depends(get_llm),
):
    if llm is None:
        raise HTTPException(503, "The assistant is not configured: set LLM_BASE_URL, LLM_API_KEY and LLM_MODEL.")
    if not request.app.state.chat_limiter.allow(user.id):
        raise HTTPException(429, "Too many messages. Wait a moment and try again.")

    state = request.app.state.chat_sessions.get(user.id, body.session_id)
    genie = Genie(llm)

    def stream():
        for event in genie.reply(state, body.message):
            yield server_sent(event)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},  # no proxy buffering
    )


@router.get("/cart", response_model=CartView)
def current_cart(user: User = Depends(auth.current_user), session: Session = Depends(get_db)):
    """What the web page's cart panel shows."""
    return cart.view_cart(session, user)
