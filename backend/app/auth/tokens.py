"""Minimal HS256 JWT helper (stdlib only, tanpa dependency tambahan)."""
import base64
import binascii
import hashlib
import hmac
import json
import os
import time
import uuid


class TokenError(Exception):
    pass


class TokenConfigError(Exception):
    pass


def _secret() -> bytes:
    value = os.getenv("AUTH_JWT_SECRET", "").strip()
    if len(value) < 32:
        raise TokenConfigError("Set AUTH_JWT_SECRET di backend/.env (minimal 32 karakter)")
    return value.encode("utf-8")


def _ttl_seconds() -> int:
    raw = os.getenv("AUTH_TOKEN_EXPIRE_MINUTES", "480").strip()
    try:
        minutes = int(raw)
    except ValueError:
        raise TokenConfigError("AUTH_TOKEN_EXPIRE_MINUTES harus berupa angka bulat positif") from None
    if minutes <= 0:
        raise TokenConfigError("AUTH_TOKEN_EXPIRE_MINUTES harus berupa angka bulat positif")
    return minutes * 60


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    try:
        return base64.urlsafe_b64decode(text + padding)
    except (ValueError, binascii.Error):
        raise TokenError("Token tidak valid") from None


def create_access_token(username: str, extra_claims: dict | None = None) -> tuple[str, int]:
    """Buat JWT HS256. Return (token, expires_in_seconds)."""
    secret = _secret()
    ttl = _ttl_seconds()
    now = int(time.time())
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {
        **(extra_claims or {}),
        "sub": username,
        "iat": now,
        "exp": now + ttl,
        "jti": uuid.uuid4().hex,
    }
    header_b64 = _b64url_encode(json.dumps(header, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    payload_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    signature = hmac.new(secret, signing_input, hashlib.sha256).digest()
    return f"{header_b64}.{payload_b64}.{_b64url_encode(signature)}", ttl


def verify_access_token(token: str) -> dict:
    """Verifikasi signature HS256, header, dan expiration JWT. Return payload dict."""
    parts = token.split(".")
    if len(parts) != 3 or not all(parts):
        raise TokenError("Token tidak valid")
    header_b64, payload_b64, sig_b64 = parts

    secret = _secret()
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii", errors="ignore")
    if signing_input.decode("ascii") != f"{header_b64}.{payload_b64}":
        raise TokenError("Token tidak valid")
    expected_sig = hmac.new(secret, signing_input, hashlib.sha256).digest()
    actual_sig = _b64url_decode(sig_b64)
    if not hmac.compare_digest(actual_sig, expected_sig):
        raise TokenError("Token tidak valid")

    try:
        header = json.loads(_b64url_decode(header_b64).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise TokenError("Token tidak valid") from None
    if not isinstance(header, dict) or header.get("alg") != "HS256" or header.get("typ") != "JWT":
        raise TokenError("Token tidak valid")

    try:
        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise TokenError("Token tidak valid") from None
    if not isinstance(payload, dict):
        raise TokenError("Token tidak valid")

    sub = payload.get("sub")
    exp = payload.get("exp")
    if not isinstance(sub, str) or not sub.strip():
        raise TokenError("Token tidak valid")
    if not isinstance(exp, (int, float)) or isinstance(exp, bool):
        raise TokenError("Token tidak valid")
    if int(time.time()) >= exp:
        raise TokenError("Token sudah kedaluwarsa")

    return payload
