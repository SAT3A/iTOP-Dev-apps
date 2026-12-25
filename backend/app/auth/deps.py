"""SATPAM: dependency FastAPI untuk verifikasi Bearer JWT."""
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.auth.tokens import TokenConfigError, TokenError, verify_access_token

bearer = HTTPBearer(auto_error=False)
_bearer_dependency = Depends(bearer)


def current_claims(credentials: HTTPAuthorizationCredentials | None = _bearer_dependency) -> dict:
    if credentials is None or credentials.scheme.lower() != "bearer" or not credentials.credentials:
        raise HTTPException(401, "Token dibutuhkan", headers={"WWW-Authenticate": "Bearer"})
    try:
        return verify_access_token(credentials.credentials)
    except TokenError as error:
        raise HTTPException(401, str(error), headers={"WWW-Authenticate": "Bearer"}) from None
    except TokenConfigError as error:
        raise HTTPException(500, str(error)) from None


_claims_dependency = Depends(current_claims)


def current_user(claims: dict = _claims_dependency) -> str:
    return claims["sub"]
