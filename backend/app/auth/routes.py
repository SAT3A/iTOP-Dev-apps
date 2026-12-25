"""Endpoint autentikasi: login lewat iTop check_credentials & cek token aktif."""
import time

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.auth.deps import current_claims
from app.auth.tokens import TokenConfigError, create_access_token
from app.fetch_tickets.itop_rest import ItopApi, ItopError

_claims_dependency = Depends(current_claims)
router = APIRouter(prefix="/auth", tags=["Auth"])

LOGIN_WINDOW_SECONDS = 60
LOGIN_MAX_FAILURES = 10
_failed_attempts: dict[str, list[float]] = {}


def reset_rate_limit():
    """Bersihkan catatan percobaan gagal (dipakai untuk test)."""
    _failed_attempts.clear()


def _client_key(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _prune_attempts(key: str, now: float) -> list[float]:
    cutoff = now - LOGIN_WINDOW_SECONDS
    recent = [ts for ts in _failed_attempts.get(key, []) if ts > cutoff]
    if recent:
        _failed_attempts[key] = recent
    else:
        _failed_attempts.pop(key, None)
    return recent


def _check_rate_limit(key: str, now: float):
    if len(_prune_attempts(key, now)) >= LOGIN_MAX_FAILURES:
        raise HTTPException(429, "Terlalu banyak percobaan login, coba lagi nanti")


def _record_failure(key: str, now: float):
    recent = _prune_attempts(key, now)
    recent.append(now)
    _failed_attempts[key] = recent


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=1, max_length=256)


@router.post("/login")
def login(body: LoginRequest, request: Request):
    key = _client_key(request)
    now = time.monotonic()
    _check_rate_limit(key, now)

    username = body.username.strip()
    if not username:
        raise HTTPException(422, "Username tidak boleh kosong")

    try:
        with ItopApi() as itop:
            ok = itop.check_credentials(username, body.password)
    except ItopError as error:
        raise HTTPException(502, f"iTop: {error}") from None

    if not ok:
        _record_failure(key, time.monotonic())
        raise HTTPException(401, "Username atau password salah")

    _failed_attempts.pop(key, None)
    try:
        token, expires_in = create_access_token(username)
    except TokenConfigError as error:
        raise HTTPException(500, str(error)) from None

    return {
        "access_token": token,
        "token_type": "bearer",
        "expires_in": expires_in,
        "username": username,
    }


@router.get("/me")
def me(claims: dict = _claims_dependency):
    return {
        "username": claims["sub"],
        "issued_at": claims.get("iat"),
        "expires_at": claims.get("exp"),
    }
