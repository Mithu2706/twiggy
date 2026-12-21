"""Signup, login and profile."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import auth
from app.db import get_db
from app.models import Profile, User
from app.schemas import LoginRequest, ProfileData, SignupRequest, TokenResponse

router = APIRouter(prefix="/api")


@router.post("/auth/signup", response_model=TokenResponse, status_code=201)
def signup(body: SignupRequest, session: Session = Depends(get_db)):
    try:
        user = auth.create_user(session, body.email.lower(), auth.hash_password(body.password))
        token = auth.issue_token(session, user)
        session.commit()
    except IntegrityError:  # the unique constraint on users.email
        raise HTTPException(409, "That email is already registered")
    return TokenResponse(token=token)


@router.post("/auth/login", response_model=TokenResponse)
def login(body: LoginRequest, session: Session = Depends(get_db)):
    user = auth.find_user_by_email(session, body.email.lower())
    if user is None or not auth.verify_password(user.password_hash, body.password):
        raise HTTPException(401, "Wrong email or password")
    token = auth.issue_token(session, user)
    session.commit()
    return TokenResponse(token=token)


@router.get("/profile", response_model=ProfileData)
def read_profile(user: User = Depends(auth.current_user), session: Session = Depends(get_db)):
    return ProfileData.model_validate(session.get(Profile, user.id), from_attributes=True)


@router.put("/profile", response_model=ProfileData)
def update_profile(
    body: ProfileData,
    user: User = Depends(auth.current_user),
    session: Session = Depends(get_db),
):
    profile = session.get(Profile, user.id)
    # Only the fields in the request. A partial update must never erase allergens by accident.
    for field, value in body.model_dump(exclude_unset=True).items():
        setattr(profile, field, value)
    session.commit()
    return ProfileData.model_validate(profile, from_attributes=True)
