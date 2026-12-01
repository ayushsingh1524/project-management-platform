"""Thin HTTP layer for authentication. Logic lives in services/auth_service.py."""
from fastapi import APIRouter, Cookie, Depends, Response
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.database.connection import get_db
from app.models import User
from app.routers.deps import get_current_user
from app.schemas.auth import LoginRequest, RegisterRequest, TokenOut, UserOut
from app.schemas.common import ApiResponse
from app.services import auth_service

router = APIRouter(prefix="/auth", tags=["Auth"])

REFRESH_COOKIE = "refresh_token"
COOKIE_PATH = "/api/auth"  # the browser only sends it to auth endpoints


def _set_refresh_cookie(response: Response, raw_token: str) -> None:
    settings = get_settings()
    response.set_cookie(
        key=REFRESH_COOKIE,
        value=raw_token,
        max_age=settings.REFRESH_TOKEN_EXPIRE_DAYS * 24 * 3600,
        httponly=True,  # JavaScript cannot read it
        secure=settings.ENVIRONMENT.lower() == "production",
        samesite="lax",
        path=COOKIE_PATH,
    )


@router.post("/register", response_model=ApiResponse[UserOut], status_code=201)
def register(payload: RegisterRequest, db: Session = Depends(get_db)):
    user = auth_service.register_user(db, payload)
    return ApiResponse[UserOut](
        message="User registered successfully", data=UserOut.model_validate(user)
    )


@router.post("/login", response_model=ApiResponse[TokenOut])
def login(payload: LoginRequest, response: Response, db: Session = Depends(get_db)):
    user, access_token, expires_in, raw_refresh = auth_service.login_user(db, payload)
    _set_refresh_cookie(response, raw_refresh)
    return ApiResponse[TokenOut](
        message="Login successful",
        data=TokenOut(
            access_token=access_token,
            expires_in=expires_in,
            user=UserOut.model_validate(user),
        ),
    )


@router.post("/refresh", response_model=ApiResponse[TokenOut])
def refresh(
    response: Response,
    refresh_token: str | None = Cookie(default=None),
    db: Session = Depends(get_db),
):
    user, access_token, expires_in, new_raw = auth_service.refresh_session(db, refresh_token)
    _set_refresh_cookie(response, new_raw)
    return ApiResponse[TokenOut](
        message="Token refreshed",
        data=TokenOut(
            access_token=access_token,
            expires_in=expires_in,
            user=UserOut.model_validate(user),
        ),
    )


@router.post("/logout", response_model=ApiResponse[None])
def logout(
    response: Response,
    refresh_token: str | None = Cookie(default=None),
    db: Session = Depends(get_db),
):
    auth_service.logout_user(db, refresh_token)
    response.delete_cookie(key=REFRESH_COOKIE, path=COOKIE_PATH)
    return ApiResponse[None](message="Logged out successfully")


@router.get("/me", response_model=ApiResponse[UserOut])
def me(current_user: User = Depends(get_current_user)):
    return ApiResponse[UserOut](data=UserOut.model_validate(current_user))
