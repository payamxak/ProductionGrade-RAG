from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import EmailStr, Field, SecretStr
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from atlasrag.api.common import AppSettings, InputModel, OutputModel, ShortName
from atlasrag.api.errors import ApiError
from atlasrag.db.models import AuthSession, User
from atlasrag.db.session import DbSession
from atlasrag.security import (
    DUMMY_HASH,
    PASSWORDS,
    Credentials,
    consume_rate,
    find_session,
    rotate,
    unauthorized,
    verify_password,
)

router = APIRouter(prefix="/auth", tags=["authentication"])
Bearer = Annotated[HTTPAuthorizationCredentials | None, Depends(HTTPBearer(auto_error=False))]


class Login(InputModel):
    email: EmailStr
    password: SecretStr = Field(min_length=1, max_length=128)


class Registration(Login):
    display_name: ShortName
    password: SecretStr = Field(min_length=12, max_length=128)


class Refresh(InputModel):
    refresh_token: SecretStr = Field(min_length=1, max_length=128)


class UserResponse(OutputModel):
    id: UUID
    email: str
    display_name: str
    created_at: datetime


class TokenResponse(OutputModel):
    access_token: str
    refresh_token: str
    expires_in: int
    token_type: Literal["bearer"] = "bearer"


def token_response(credentials: Credentials) -> TokenResponse:
    return TokenResponse.model_validate(credentials)


def client_host(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def current_user(db: DbSession, bearer: Bearer) -> User:
    if bearer is None:
        raise unauthorized()
    return find_session(db, bearer.credentials)[1]


CurrentUser = Annotated[User, Depends(current_user)]


@router.post("/register", response_model=UserResponse, status_code=201)
def register(data: Registration, db: DbSession, settings: AppSettings, request: Request) -> User:
    consume_rate(db, f"register:{client_host(request)}", settings.auth_rate_per_minute)
    user = User(
        email=data.email.lower(),
        display_name=data.display_name,
        password_hash=PASSWORDS.hash(data.password.get_secret_value()),
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise ApiError(
            409, "registration_conflict", "Unable to register with these details."
        ) from None
    return user


@router.post("/login")
def login(data: Login, db: DbSession, settings: AppSettings, request: Request) -> TokenResponse:
    email = data.email.lower()
    consume_rate(db, f"login-ip:{client_host(request)}", settings.auth_rate_per_minute)
    consume_rate(db, f"login-account:{email}", settings.auth_rate_per_minute)
    user = db.scalar(select(User).where(User.email == email))
    password = data.password.get_secret_value()
    if not verify_password(user.password_hash if user else DUMMY_HASH, password):
        raise unauthorized()
    if user is None or not user.is_active:
        raise unauthorized()
    if PASSWORDS.check_needs_rehash(user.password_hash):
        user.password_hash = PASSWORDS.hash(password)
    now = datetime.now(UTC)
    user.last_login_at = now
    session = AuthSession(user_id=user.id)
    result = rotate(session, settings, now, new_session=True)
    db.add(session)
    db.commit()
    return token_response(result)


@router.post("/refresh")
def refresh(data: Refresh, db: DbSession, settings: AppSettings, request: Request) -> TokenResponse:
    consume_rate(db, f"refresh:{client_host(request)}", settings.auth_rate_per_minute)
    session, _user = find_session(
        db, data.refresh_token.get_secret_value(), refresh=True, lock=True
    )
    now = datetime.now(UTC)
    if session.refresh_expires_at <= now:
        raise unauthorized()
    result = rotate(session, settings, now)
    db.commit()
    return token_response(result)


@router.post("/logout", status_code=204)
def logout(db: DbSession, bearer: Bearer) -> None:
    if bearer is None:
        raise unauthorized()
    session, _user = find_session(db, bearer.credentials, lock=True)
    session.revoked_at = datetime.now(UTC)
    db.commit()


@router.get("/me", response_model=UserResponse)
def me(user: CurrentUser) -> User:
    return user
