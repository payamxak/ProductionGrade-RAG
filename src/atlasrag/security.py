import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from hashlib import sha256
from secrets import token_urlsafe
from time import time

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from sqlalchemy import case, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from atlasrag.api.errors import ApiError
from atlasrag.config import Settings
from atlasrag.db.models import AuthSession, RateWindow, User

PASSWORDS = PasswordHasher()
DUMMY_HASH = PASSWORDS.hash(token_urlsafe(32))
TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{43}\Z")


def unauthorized() -> ApiError:
    return ApiError(
        401,
        "invalid_credentials",
        "Valid credentials are required.",
        {"WWW-Authenticate": "Bearer"},
    )


def digest(secret: str) -> str:
    return sha256(secret.encode("utf-8")).hexdigest()


def verify_password(encoded: str, password: str) -> bool:
    try:
        return PASSWORDS.verify(encoded, password)
    except (VerificationError, InvalidHashError):
        return False


@dataclass(frozen=True)
class Credentials:
    access_token: str
    refresh_token: str
    expires_in: int


def rotate(
    session: AuthSession, settings: Settings, now: datetime, *, new_session: bool = False
) -> Credentials:
    access, refresh = token_urlsafe(32), token_urlsafe(32)
    session.access_digest, session.refresh_digest = digest(access), digest(refresh)
    if new_session:
        session.refresh_expires_at = now + timedelta(days=settings.refresh_token_days)
    session.access_expires_at = min(
        now + timedelta(minutes=settings.access_token_minutes), session.refresh_expires_at
    )
    return Credentials(access, refresh, int((session.access_expires_at - now).total_seconds()))


def find_session(
    db: Session, raw: str, *, refresh: bool = False, lock: bool = False
) -> tuple[AuthSession, User]:
    if not TOKEN_PATTERN.fullmatch(raw):
        raise unauthorized()
    column = AuthSession.refresh_digest if refresh else AuthSession.access_digest
    expiry = AuthSession.refresh_expires_at if refresh else AuthSession.access_expires_at
    statement = (
        select(AuthSession, User)
        .join(User, User.id == AuthSession.user_id)
        .where(
            column == digest(raw),
            expiry > func.now(),
            AuthSession.revoked_at.is_(None),
            User.is_active.is_(True),
        )
    )
    if lock:
        statement = statement.with_for_update(of=AuthSession)
    result = db.execute(statement).one_or_none()
    if result is None:
        raise unauthorized()
    return result[0], result[1]


def consume_rate(db: Session, scope: str, limit: int) -> None:
    timestamp = int(time())
    bucket = timestamp // 60
    statement = insert(RateWindow).values(scope=digest(scope), bucket=bucket, count=1)
    count = db.scalar(
        statement.on_conflict_do_update(
            index_elements=[RateWindow.scope],
            set_={
                "bucket": bucket,
                "count": case(
                    (RateWindow.bucket == bucket, func.least(RateWindow.count + 1, limit + 1)),
                    else_=1,
                ),
            },
        ).returning(RateWindow.count)
    )
    db.commit()
    if count is None or count > limit:
        raise ApiError(
            429, "rate_limited", "Too many requests.", {"Retry-After": str(60 - timestamp % 60)}
        )
