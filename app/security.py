import secrets
import time

import bcrypt
import jwt
from fastapi import Header, HTTPException, Request
from pydantic import BaseModel

from .config import Settings

ROLE_LEVEL = {"viewer": 1, "analyst": 2, "admin": 3}
DEMO_USERS = ("viewer", "analyst", "admin")
_DUMMY_HASH = bcrypt.hashpw(b"kaji-dummy-password", bcrypt.gensalt(rounds=10))


class User(BaseModel):
    username: str
    role: str


def ensure_secret(settings: Settings) -> bool:
    """Generate an ephemeral signing secret when none is configured. Returns True if generated."""
    if settings.jwt_secret:
        return False
    settings.jwt_secret = secrets.token_urlsafe(32)
    return True


def seed_users(settings: Settings) -> dict[str, tuple[bytes, str]]:
    hashed = bcrypt.hashpw(settings.demo_password.encode(), bcrypt.gensalt(rounds=10))
    return {name: (hashed, name) for name in DEMO_USERS}


def verify_login(users: dict[str, tuple[bytes, str]], username: str, password: str) -> str | None:
    entry = users.get(username)
    # Always run bcrypt so unknown usernames cost the same time as known ones.
    hashed = entry[0] if entry else _DUMMY_HASH
    try:
        ok = bcrypt.checkpw(password.encode(), hashed)
    except ValueError:
        # bcrypt rejects passwords longer than 72 bytes.
        return None
    if not entry or not ok:
        return None
    return entry[1]


def issue_token(settings: Settings, username: str, role: str) -> str:
    now = int(time.time())
    claims = {
        "sub": username,
        "role": role,
        "iat": now,
        "exp": now + settings.jwt_ttl_seconds,
    }
    return jwt.encode(claims, settings.jwt_secret, algorithm="HS256")


def _user_from_header(request: Request, authorization: str | None) -> User:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(401, "Missing bearer token", headers={"WWW-Authenticate": "Bearer"})
    token = authorization.split(" ", 1)[1].strip()
    try:
        claims = jwt.decode(
            token,
            request.app.state.settings.jwt_secret,
            algorithms=["HS256"],
            options={"require": ["exp", "sub"]},
        )
    except jwt.ExpiredSignatureError:
        raise HTTPException(401, "Token expired")
    except jwt.PyJWTError:
        raise HTTPException(401, "Invalid token")
    entry = request.app.state.users.get(claims.get("sub", ""))
    if not entry:
        raise HTTPException(401, "Unknown user")
    # Role comes from the server store, not from the token body.
    return User(username=claims["sub"], role=entry[1])


def require_role(minimum: str):
    def dependency(request: Request, authorization: str | None = Header(default=None)) -> User:
        user = _user_from_header(request, authorization)
        if ROLE_LEVEL[user.role] < ROLE_LEVEL[minimum]:
            raise HTTPException(403, f"Requires role {minimum}")
        return user

    return dependency
