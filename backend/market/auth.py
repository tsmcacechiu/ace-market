"""Sign-in with Google, sessions, roles and user approval (plan/auth/SKILL.md).

- The frontend gets an ID token from Google Identity Services and POSTs it to /api/auth/google.
- We verify it, find or create the user, and set an HttpOnly session cookie. The cookie holds a
  random token; the database stores only its sha256, so disabling a user (deleting the rows)
  logs them out at once.
- The very first user is admin + active; everyone after is member + pending until approved.
"""

import hashlib
import hmac
import logging
import secrets
import threading
from collections.abc import Iterator
from datetime import datetime, timedelta

from fastapi import Depends, HTTPException, Request, Security
from fastapi.security import APIKeyHeader
from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import Session

from market import config
from market.config import GOOGLE_CLIENT_ID, SESSION_DAYS
from market.db import SessionLocal
from market.models import User, UserSession

log = logging.getLogger("market.auth")

SESSION_COOKIE = "market_session"
ROLES = ("admin", "member")
STATUSES = ("pending", "active", "disabled")

# "Is this the first user?" and the insert must not interleave (two people signing in at once
# would both become admin). Render runs one instance, so a process lock is enough; on Postgres a
# transaction-level advisory lock also covers several processes.
_signup_lock = threading.Lock()
_SIGNUP_LOCK_KEY = 0x6D61726B  # arbitrary, constant


class InvalidToken(Exception):
    pass


def get_db() -> Iterator[Session]:
    with SessionLocal() as session:
        yield session


def verify_google_token(credential: str) -> dict:
    """Claims of a Google ID token (signature, audience, expiry checked). Raises InvalidToken."""
    from google.auth.exceptions import GoogleAuthError
    from google.auth.transport import requests as google_requests
    from google.oauth2 import id_token

    try:
        # A few seconds of leeway: a server clock slightly behind Google's would otherwise reject
        # fresh tokens as "used too early".
        claims = id_token.verify_oauth2_token(
            credential, google_requests.Request(), GOOGLE_CLIENT_ID, clock_skew_in_seconds=10
        )
    except (ValueError, GoogleAuthError) as e:
        raise InvalidToken(str(e)) from None
    if not claims.get("sub") or not claims.get("email") or not claims.get("email_verified"):
        raise InvalidToken("token has no verified email")
    return claims


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def login(db: Session, claims: dict, now: datetime | None = None) -> tuple[User, str | None]:
    """Find or create the user for these Google claims. Returns (user, session token); the token
    is None for a disabled user, who gets no session."""
    now = now or datetime.now()
    with _signup_lock:
        if db.get_bind().dialect.name == "postgresql":
            db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _SIGNUP_LOCK_KEY})
        user = db.scalar(select(User).where(User.google_sub == claims["sub"]))
        if user is None:
            first = db.scalar(select(func.count()).select_from(User)) == 0
            user = User(
                google_sub=claims["sub"],
                role="admin" if first else "member",
                status="active" if first else "pending",
                created_at=now,
                email_alerts=True,
            )
            db.add(user)
            log.info("new user (%s)", "first user → admin" if first else "pending approval")
        user.email = claims["email"]
        user.name = claims.get("name")
        user.picture = claims.get("picture")
        user.last_login_at = now
        db.flush()

        token = None
        if user.status != "disabled":
            token = secrets.token_urlsafe(32)
            db.execute(delete(UserSession).where(UserSession.user_id == user.id, UserSession.expires_at <= now))
            db.add(
                UserSession(
                    token_hash=hash_token(token),
                    user_id=user.id,
                    created_at=now,
                    expires_at=now + timedelta(days=SESSION_DAYS),
                )
            )
        db.commit()
    log.info("login user=%s status=%s", user.id, user.status)
    return user, token


def logout(db: Session, token: str | None) -> None:
    if token:
        db.execute(delete(UserSession).where(UserSession.token_hash == hash_token(token)))
        db.commit()


def current_user(request: Request, db: Session = Depends(get_db)) -> User | None:
    """The signed-in user, or None (no / unknown / expired cookie, or a disabled account)."""
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        return None
    user = db.scalar(
        select(User)
        .join(UserSession, UserSession.user_id == User.id)
        .where(UserSession.token_hash == hash_token(token), UserSession.expires_at > datetime.now())
    )
    if user is None or user.status == "disabled":
        return None
    return user


def can_view_strategy(user: User | None) -> bool:
    return user is not None and user.status == "active"


def require_member(request: Request, user: User | None = Depends(current_user)) -> User:
    """An approved user: 401 when not signed in, 403 `pending` while waiting for approval."""
    if user is None:
        log.info("blocked %s: not signed in (401)", request.url.path)
        raise HTTPException(401, "login required")
    if user.status != "active":
        log.info("blocked %s: user=%s %s (403)", request.url.path, user.id, user.status)
        raise HTTPException(403, user.status)
    return user


def require_admin(request: Request, user: User = Depends(require_member)) -> User:
    if user.role != "admin":
        log.info("blocked %s: user=%s not admin (403)", request.url.path, user.id)
        raise HTTPException(403, "admin only")
    return user


# auto_error=False: a missing header falls through to the session check. Declaring it as a security
# scheme also gives Swagger an "Authorize" button for the key.
api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False, description="Jobs API key")


def valid_jobs_api_key(key: str | None) -> bool:
    """True when `key` equals JOBS_API_KEY. Both sides are hashed first so the constant-time
    compare also hides the key's length. Always False when no key is configured."""
    expected = config.JOBS_API_KEY
    if not key or not expected:
        return False
    return hmac.compare_digest(hash_token(key), hash_token(expected))


def require_admin_or_api_key(
    request: Request,
    key: str | None = Security(api_key_header),
    user: User | None = Depends(current_user),
) -> User | None:
    """A valid X-API-Key header, or else a signed-in admin (same 401 / 403 as require_admin).
    Returns None for key access."""
    if key:
        if not config.JOBS_API_KEY:
            log.warning("blocked %s: API key sent but JOBS_API_KEY is not set (503)", request.url.path)
            raise HTTPException(503, "API key access is not configured on the server (JOBS_API_KEY unset)")
        if valid_jobs_api_key(key):
            log.info("%s via API key", request.url.path)
            return None
        log.info("blocked %s: bad API key (401)", request.url.path)
        raise HTTPException(401, "invalid API key")
    return require_admin(request, require_member(request, user))


def user_dict(user: User, admin_view: bool = False) -> dict:
    d = {
        "id": user.id,
        "email": user.email,
        "name": user.name,
        "picture": user.picture,
        "role": user.role,
        "status": user.status,
        "email_alerts": user.email_alerts,
    }
    if admin_view:
        iso = lambda t: t.isoformat() if t else None  # noqa: E731
        d.update(
            created_at=iso(user.created_at),
            last_login_at=iso(user.last_login_at),
            reviewed_at=iso(user.reviewed_at),
            reviewed_by=user.reviewed_by,
        )
    return d


def list_users(db: Session) -> list[User]:
    """Pending first (they need a decision), then oldest first."""
    users = db.scalars(select(User).order_by(User.created_at, User.id)).all()
    return sorted(users, key=lambda u: u.status != "pending")


def update_user(
    db: Session,
    admin: User,
    user_id: int,
    status: str | None = None,
    role: str | None = None,
    now: datetime | None = None,
) -> User:
    """Approve / disable / re-enable a user or change their role. An admin cannot demote or
    disable themselves, and the last active admin can never be removed."""
    now = now or datetime.now()
    if status is not None and status not in ("active", "disabled"):
        raise HTTPException(400, "status must be active or disabled")
    if role is not None and role not in ROLES:
        raise HTTPException(400, "role must be admin or member")
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(404, "unknown user")

    removes_admin = user.role == "admin" and user.status == "active" and (
        role == "member" or status == "disabled"
    )
    if removes_admin:
        if user.id == admin.id:
            raise HTTPException(400, "you cannot demote or disable yourself")
        admins = db.scalar(
            select(func.count()).select_from(User).where(User.role == "admin", User.status == "active")
        )
        if admins <= 1:
            raise HTTPException(400, "the last admin cannot be removed")

    if role is not None:
        user.role = role
    if status is not None and status != user.status:
        user.status = status
        user.reviewed_at, user.reviewed_by = now, admin.id
        if status == "disabled":
            db.execute(delete(UserSession).where(UserSession.user_id == user.id))
    db.commit()
    log.info("admin=%s updated user=%s status=%s role=%s", admin.id, user.id, user.status, user.role)
    return user
