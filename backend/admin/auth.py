"""Authentication, identity, and CSRF helpers for the admin and web APIs.

Authentication is delegated to Azure App Service built-in authentication
(Easy Auth). The platform authenticates users and injects the signed client
principal into ``X-MS-CLIENT-PRINCIPAL`` on requests reaching the app.
"""

from __future__ import annotations

import base64
import binascii
import hmac
import os
import secrets
from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, ValidationError

from backend.version import is_production

ADMIN_APP_ROLE = "TAIC.Admin"

_EMAIL_CLAIMS = (
    "email",
    "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/emailaddress",
)
_USERNAME_CLAIMS = (
    "preferred_username",
    "upn",
    "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/upn",
)
_NAME_CLAIMS = (
    "name",
    "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/name",
)
_ROLE_CLAIMS = (
    "roles",
    "http://schemas.microsoft.com/ws/2008/06/identity/claims/role",
)


class _Claim(BaseModel):
    """One Easy Auth principal claim entry."""

    model_config = ConfigDict(extra="ignore", strict=True)

    typ: str
    val: str


class _ClientPrincipal(BaseModel):
    """Decoded Easy Auth client principal payload."""

    model_config = ConfigDict(extra="ignore", strict=True)

    auth_typ: str
    claims: list[_Claim]
    name_typ: str | None = None
    role_typ: str | None = None


@dataclass(frozen=True)
class AuthenticatedUser:
    """Per-request authenticated user context resolved by Easy Auth."""

    username: str
    display_name: str
    claims: dict[str, Any]
    is_admin: bool


def easy_auth_enabled() -> bool:
    """Return whether App Service Easy Auth is enabled for this process.

    The platform injects ``WEBSITE_AUTH_ENABLED`` into the container. Headers
    are only trusted when this is true so locally supplied headers cannot
    impersonate users.

    Returns:
        bool: True when ``WEBSITE_AUTH_ENABLED`` is true.
    """
    return os.getenv("WEBSITE_AUTH_ENABLED", "").strip().lower() == "true"


def _first_claim(
    claims: dict[str, list[str]],
    claim_types: tuple[str, ...] | list[str],
) -> str:
    """Return the first non-empty claim value for the given claim types.

    Args:
        claims: Claims grouped by type.
        claim_types: Claim types to inspect in priority order.

    Returns:
        str: First non-empty value, or an empty string.
    """
    for claim_type in claim_types:
        for value in claims.get(claim_type, []):
            stripped = value.strip()
            if stripped:
                return stripped
    return ""


def _claim_types(base: tuple[str, ...], extra: Any) -> list[str]:
    """Combine standard claim types with an optional claim type from payload.

    Args:
        base: Standard claim type names.
        extra: Optional claim type value from the principal metadata.

    Returns:
        list[str]: Claim types to inspect.
    """
    claim_types = list(base)
    if isinstance(extra, str) and extra.strip() and extra not in claim_types:
        claim_types.append(extra)
    return claim_types


def _roles_from_claims(
    claims: dict[str, list[str]],
    role_typ: str | None,
) -> list[str]:
    """Extract unique role values from standard and mapped role claims.

    Args:
        claims: Claims grouped by type.
        role_typ: Role claim type from the principal metadata, if any.

    Returns:
        list[str]: Role values in claim order.
    """
    roles: list[str] = []
    for claim_type in _claim_types(_ROLE_CLAIMS, role_typ):
        for value in claims.get(claim_type, []):
            stripped = value.strip()
            if stripped and stripped not in roles:
                roles.append(stripped)
    return roles


def decode_client_principal(header_value: str | None) -> dict[str, Any] | None:
    """Decode an Easy Auth ``X-MS-CLIENT-PRINCIPAL`` header.

    Claims are normalised into the small identity shape used by the app:
    ``name``, ``preferred_username``, ``upn``, ``email``, and ``roles``. Both
    standard and claims-mapped Entra claim names are accepted.

    Args:
        header_value: Raw Base64-encoded header value.

    Returns:
        dict[str, Any] | None: Normalised claims, or None when malformed.
    """
    if not header_value:
        return None
    try:
        padded = header_value.strip()
        padded += "=" * (-len(padded) % 4)
        raw = base64.b64decode(padded, validate=True)
        principal = _ClientPrincipal.model_validate_json(raw)
    except (binascii.Error, UnicodeDecodeError, ValidationError):
        return None

    auth_typ = principal.auth_typ.strip()
    if not auth_typ:
        return None
    claims: dict[str, list[str]] = {}
    for claim in principal.claims:
        claims.setdefault(claim.typ, []).append(claim.val)

    roles = _roles_from_claims(claims, principal.role_typ)
    username = _first_claim(claims, _USERNAME_CLAIMS)
    email = _first_claim(claims, _EMAIL_CLAIMS)
    if not email and "@" in username:
        email = username
    name = _first_claim(
        claims,
        _claim_types(_NAME_CLAIMS, principal.name_typ),
    )

    user: dict[str, Any] = {
        "auth_typ": auth_typ,
        "name": name or username or email,
        "roles": roles,
    }
    if username:
        user["preferred_username"] = username
    if email:
        user["email"] = email
    upn = _first_claim(
        claims,
        ("upn", "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/upn"),
    )
    if upn:
        user["upn"] = upn
    return user


def easy_auth_user(request: Request) -> dict[str, Any]:
    """Return Easy Auth claims from the request.

    Args:
        request: Current request.

    Returns:
        dict[str, Any]: Normalised claims, or an empty dict.
    """
    if not easy_auth_enabled():
        return {}
    return (
        decode_client_principal(request.headers.get("x-ms-client-principal")) or {}
    )


def _claim_roles(user: dict[str, Any]) -> list[str]:
    """Return roles from the normalised user claims.

    Args:
        user: Request user claims.

    Returns:
        list[str]: Lower-case role values.
    """
    raw_roles = user.get("roles")
    if isinstance(raw_roles, str):
        raw_roles = [raw_roles]
    if not isinstance(raw_roles, list):
        return []
    return [str(role).strip().casefold() for role in raw_roles if str(role).strip()]


def _dev_no_login() -> bool:
    """Return whether the local no-login mode is active.

    Returns:
        bool: True for NO_LOGIN=true outside production.
    """
    no_login = os.getenv("NO_LOGIN", "false").strip().lower() == "true"
    return no_login and not is_production()


def request_user(request: Request) -> dict[str, Any]:
    """Return the authenticated user claims for a request.

    Easy Auth claims are preferred. Non-production runs can opt into the
    explicit NO_LOGIN=true mode, which never applies in deployed or production
    environments. The synthetic local user receives the admin role so the admin
    console and all data views can be developed locally.

    Args:
        request: Current request.

    Returns:
        dict[str, Any]: User claims, or an empty dict.
    """
    easy_auth_claims = easy_auth_user(request)
    if easy_auth_claims:
        return easy_auth_claims
    if _dev_no_login():
        email = dev_email()
        return {
            "name": email,
            "preferred_username": email,
            "email": email,
            "roles": [ADMIN_APP_ROLE],
        }
    return {}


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
        user: Normalised Easy Auth/Session user claims.

    Returns:
        str: Normalised email address.

    Raises:
        UserIdentityError: If the claims contain no email address.
    """
    email = user.get("email")
    if isinstance(email, str) and email.strip():
        normalised = email.strip().lower()
        if "@" in normalised:
            return normalised
    msg = "Signed-in user has no valid email claim; cannot determine conversation owner"
    raise UserIdentityError(msg)


def _identity_candidates(user: dict[str, Any]) -> list[str]:
    """Return identities that may be displayed for an admin.

    Args:
        user: Request user claims.

    Returns:
        list[str]: Lower-case identity candidates.
    """
    candidates: list[str] = []
    for key in ("email", "preferred_username", "upn"):
        value = user.get(key)
        if isinstance(value, str) and value.strip():
            candidate = value.strip().casefold()
            if candidate not in candidates:
                candidates.append(candidate)
    return candidates


def _admin_identity(user: dict[str, Any]) -> str | None:
    """Return the admin identity when the user has the admin app role.

    Args:
        user: Request user claims.

    Returns:
        str | None: Admin identity, or None when the role is missing.
    """
    role = ADMIN_APP_ROLE.casefold()
    if role in _claim_roles(user):
        candidates = _identity_candidates(user)
        return candidates[0] if candidates else f"role:{role}"
    return None


def current_admin(request: Request) -> str | None:
    """Return the matching admin identity, or None.

    Access is granted only by an assigned Entra app role.

    Args:
        request: Current request.

    Returns:
        str | None: The matching identity, or ``role:<value>`` when no
        email/UPN claim is available.
    """
    return _admin_identity(request_user(request))


def require_user(request: Request) -> AuthenticatedUser:
    """FastAPI dependency returning the authenticated user for one request.

    The returned value is created per request; no user state is cached in
    module globals or shared between concurrent requests.

    Args:
        request: Current request.

    Returns:
        AuthenticatedUser: Resolved user context for this request.

    Raises:
        HTTPException: 401 when there is no valid authenticated identity.
    """
    claims = request_user(request)
    if not claims:
        raise HTTPException(status_code=401, detail="Not authenticated")
    try:
        username = user_identity(claims)
    except UserIdentityError as exc:
        raise HTTPException(status_code=401, detail="Not authenticated") from exc
    return AuthenticatedUser(
        username=username,
        display_name=str(claims.get("name") or username),
        claims=claims,
        is_admin=_admin_identity(claims) is not None,
    )


def require_admin(user: Annotated[AuthenticatedUser, Depends(require_user)]) -> str:
    """FastAPI dependency returning the admin identity for one request.

    Args:
        user: Authenticated user resolved for the current request.

    Returns:
        str: Matching admin identity.

    Raises:
        HTTPException: 401 when unauthenticated (from require_user), 403 when
            authenticated without the admin role.
    """
    identity = _admin_identity(user.claims)
    if identity:
        return identity
    raise HTTPException(status_code=403, detail="Admin access required")


CurrentUser = Annotated[AuthenticatedUser, Depends(require_user)]
AdminUser = Annotated[str, Depends(require_admin)]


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
