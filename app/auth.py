"""Signup, login, password hashing and bearer tokens.

Tokens are random strings. Only an HMAC of each token is stored, so a copy of
the database cannot be used to log in.
"""

import hashlib
import hmac
import secrets

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import config
from app.db import get_db
from app.models import ApiToken, Profile, User

password_hasher = PasswordHasher()

# Stored for eval users: it is not a valid argon2 hash, so no password matches it.
NO_PASSWORD = "!"


def hash_password(password: str) -> str:
    return password_hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return password_hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def _hash_token(token: str) -> str:
    return hmac.new(config.token_secret().encode(), token.encode(), hashlib.sha256).hexdigest()


def issue_token(session: Session, user: User) -> str:
    """Create a new token for the user. The caller commits."""
    token = secrets.token_urlsafe(32)
    session.add(ApiToken(token_hash=_hash_token(token), user_id=user.id))
    return token


def create_user(session: Session, email: str, password_hash: str, **profile_fields) -> User:
    """Add a user and their profile. The caller commits."""
    user = User(email=email, password_hash=password_hash)
    session.add(user)
    session.flush()  # assigns user.id
    session.add(Profile(user_id=user.id, **profile_fields))
    return user


def find_user_by_email(session: Session, email: str) -> User | None:
    return session.scalar(select(User).where(User.email == email))


def get_current_user(session: Session, token: str | None) -> User | None:
    """The user a token belongs to, or None. Shared by the REST API and the MCP server."""
    if not token:
        return None
    stored = session.get(ApiToken, _hash_token(token))
    return session.get(User, stored.user_id) if stored else None


bearer_scheme = HTTPBearer(auto_error=False)


def current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    session: Session = Depends(get_db),
) -> User:
    """FastAPI dependency: the logged-in user, or 401."""
    user = get_current_user(session, credentials.credentials if credentials else None)
    if user is None:
        raise HTTPException(401, "Invalid or missing bearer token", {"WWW-Authenticate": "Bearer"})
    return user
