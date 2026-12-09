"""Authentication, identity, and CSRF helpers for the admin and web APIs."""

from __future__ import annotations

import hmac
import logging
import os
import secrets
from typing import TYPE_CHECKING, Any

from fastapi import HTTPException

from backend.version import is_production

if TYPE_CHECKING:
    from fastapi import Request

logger = logging.getLogger(__name__)


ADMIN_APP_ROLE = "TAIC.Admin"


def _claim_roles(user: dict[str, Any]) -> list[str]:
    """Return roles from the user claims or nested userinfo claims.

    Args:
        user: Session user claims.

    Returns:
        list[str]: Lower-case role values.
    """
    raw_roles = user.get("roles")
    if not isinstance(raw_roles, list):
        userinfo = user.get("userinfo")
        raw_roles = userinfo.get("roles") if isinstance(userinfo, dict) else None
    if isinstance(raw_roles, str):
        raw_roles = [raw_roles]
    if not isinstance(raw_roles, list):
        return []
    return [str(role).strip().casefold() for role in raw_roles if str(role).strip()]


def _dev_no_login() -> bool:
    """Return whether the developer no-login mode is active.

    Returns:
        bool: True for DEV=true and NO_LOGIN=true.
    """
    dev = os.getenv("DEV", "false").strip().lower() == "true"
    no_login = os.getenv("NO_LOGIN", "false").strip().lower() == "true"
    return dev and no_login and not is_production()


def _session_user(request: Request) -> dict[str, Any]:
    """Return the logged-in user claims, including dev no-login mode.

    Args:
        request: Current request.

    Returns:
        dict[str, Any]: User claims, or an empty dict.
    """
    user = request.session.get("user")
    if isinstance(user, dict):
        return user
    if _dev_no_login():
        email = dev_email()
        user = {
            "name": email,
            "preferred_username": email,
            "email": email,
        }
        request.session["user"] = user
        return user
    return {}


def session_user(request: Request) -> dict[str, Any]:
    """Return the signed-in user claims, including dev no-login mode.

    Args:
        request: Current request.

    Returns:
        dict[str, Any]: User claims, or an empty dict.
    """
    return _session_user(request)


class UserIdentityError(ValueError):
    """Raised when a signed-in user has no valid email claim."""


def dev_email() -> str:
    """Return the required development identity email.

    ``DEV_EMAIL`` has no default. The application refuses to start when
    no-login mode is enabled without it, and request handling never falls back
    to a placeholder identity.

    Returns:
        str: Normalised development email address.

    Raises:
        UserIdentityError: If ``DEV_EMAIL`` is missing or invalid.
    """
    email = os.getenv("DEV_EMAIL", "").strip().lower()
    if not email or "@" not in email:
        msg = (
            "DEV_EMAIL must be set to a valid email address when "
            "NO_LOGIN=true (for example smart-tools-dev@taic.org.nz)"
        )
        raise UserIdentityError(msg)
    return email


def user_identity(user: dict[str, Any]) -> str:
    """Return the email address used for conversation ownership.

    Args:
        user: OIDC/session user claims.

    Returns:
        str: Normalised email address.

    Raises:
        UserIdentityError: If the OIDC claims contain no email address.
    """
    email = user.get("email")
    if not (isinstance(email, str) and email.strip()):
        userinfo = user.get("userinfo")
        if isinstance(userinfo, dict):
            email = userinfo.get("email")
    if isinstance(email, str) and email.strip():
        normalised = email.strip().lower()
        if "@" in normalised:
            return normalised
    msg = "Signed-in user has no valid email claim; cannot determine conversation owner"
    raise UserIdentityError(msg)


def _identity_candidates(user: dict[str, Any]) -> list[str]:
    """Return identities that may match the admin allowlist.

    Args:
        user: Session user claims.

    Returns:
        list[str]: Lower-case identity candidates.
    """
    candidates: list[str] = []
    userinfo = user.get("userinfo")
    nested = userinfo if isinstance(userinfo, dict) else {}
    for key in ("email", "preferred_username", "upn"):
        value = user.get(key) or nested.get(key)
        if isinstance(value, str) and value.strip():
            candidate = value.strip().casefold()
            if candidate not in candidates:
                candidates.append(candidate)
    return candidates


def current_admin(request: Request) -> str | None:
    """Return the matching admin identity, or None.

    Access is granted only by an assigned Entra app role.

    Args:
        request: Current request.

    Returns:
        str | None: The matching identity, or ``role:<value>`` when no
        email/UPN claim is available.
    """
    user = _session_user(request)
    role = ADMIN_APP_ROLE.casefold()
    if role in _claim_roles(user):
        candidates = _identity_candidates(user)
        return candidates[0] if candidates else f"role:{role}"
    return None


def csrf_token(request: Request) -> str:
    """Return the session CSRF token, creating it when needed.

    Args:
        request: Current request.

    Returns:
        str: CSRF token.
    """
    token = request.session.get("admin_csrf")
    if not isinstance(token, str) or not token:
        token = secrets.token_urlsafe(32)
        request.session["admin_csrf"] = token
    return token


def verify_csrf(request: Request) -> None:
    """Validate the session CSRF token from the request header.

    Args:
        request: Current request.

    Raises:
        HTTPException: 403 when the token is missing or invalid.
    """
    expected = request.session.get("admin_csrf")
    submitted = request.headers.get("x-csrf-token", "")
    valid = (
        isinstance(expected, str)
        and bool(submitted)
        and hmac.compare_digest(
            expected.encode("utf-8", "surrogatepass"),
            submitted.encode("utf-8", "surrogatepass"),
        )
    )
    if not valid:
        raise HTTPException(status_code=403, detail="Invalid CSRF token")
