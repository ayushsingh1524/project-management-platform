"""Authentication business logic. No HTTP and no authorization rules here."""
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import ConflictError, UnauthorizedError
from app.core.security import (
    DUMMY_HASH,
    create_access_token,
    generate_refresh_token,
    hash_password,
    hash_refresh_token,
    verify_password,
)
from app.models import RefreshToken, User
from app.schemas.auth import LoginRequest, RegisterRequest

logger = logging.getLogger(__name__)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: datetime) -> datetime:
    """Some databases (SQLite) return naive datetimes; treat them as UTC."""
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def register_user(db: Session, data: RegisterRequest) -> User:
    email = data.email.lower()
    if db.scalar(select(User).where(User.email == email)):
        raise ConflictError("A user with this email already exists")

    user = User(name=data.name, email=email, password_hash=hash_password(data.password))
    db.add(user)
    try:
        db.commit()
    except IntegrityError:  # two simultaneous registrations with the same email
        db.rollback()
        raise ConflictError("A user with this email already exists")
    db.refresh(user)
    logger.info("User registered: %s", user.id)
    return user


def _issue_tokens(db: Session, user: User) -> tuple[str, int, str]:
    """Create an access token and a stored (hashed) refresh token."""
    settings = get_settings()
    access_token, expires_in = create_access_token(user.id)
    raw_refresh, refresh_hash = generate_refresh_token()
    db.add(
        RefreshToken(
            user_id=user.id,
            token_hash=refresh_hash,
            expires_at=_now() + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS),
        )
    )
    db.commit()
    return access_token, expires_in, raw_refresh


def login_user(db: Session, data: LoginRequest) -> tuple[User, str, int, str]:
    user = db.scalar(select(User).where(User.email == data.email.lower()))
    if user is None:
        verify_password(data.password, DUMMY_HASH)  # equalize timing
        logger.warning("Login failed: unknown email")
        raise UnauthorizedError("Invalid email or password")
    if not verify_password(data.password, user.password_hash):
        logger.warning("Login failed: wrong password for user %s", user.id)
        raise UnauthorizedError("Invalid email or password")

    access_token, expires_in, raw_refresh = _issue_tokens(db, user)
    logger.info("User logged in: %s", user.id)
    return user, access_token, expires_in, raw_refresh


def _revoke_all_for_user(db: Session, user_id) -> None:
    db.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=_now())
    )


def refresh_session(db: Session, raw_token: str | None) -> tuple[User, str, int, str]:
    """Rotate the refresh token and issue a new access token."""
    if not raw_token:
        raise UnauthorizedError("Refresh token missing")

    stored = db.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == hash_refresh_token(raw_token))
    )
    if stored is None:
        raise UnauthorizedError("Invalid refresh token")

    if stored.revoked_at is not None:
        # A revoked token was presented again: assume theft, kill every session.
        _revoke_all_for_user(db, stored.user_id)
        db.commit()
        logger.warning("Refresh token reuse detected for user %s", stored.user_id)
        raise UnauthorizedError("Refresh token has been revoked")

    if _aware(stored.expires_at) <= _now():
        raise UnauthorizedError("Refresh token has expired")

    user = db.get(User, stored.user_id)
    if user is None:
        raise UnauthorizedError("Invalid refresh token")

    stored.revoked_at = _now()  # rotation: each refresh token works once
    access_token, expires_in, new_raw = _issue_tokens(db, user)
    return user, access_token, expires_in, new_raw


def logout_user(db: Session, raw_token: str | None) -> None:
    """Revoke the refresh token server-side. Safe to call repeatedly."""
    if not raw_token:
        return
    stored = db.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == hash_refresh_token(raw_token))
    )
    if stored is not None and stored.revoked_at is None:
        stored.revoked_at = _now()
        db.commit()
        logger.info("User logged out: %s", stored.user_id)
