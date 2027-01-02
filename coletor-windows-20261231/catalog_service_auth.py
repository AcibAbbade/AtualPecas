"""Service-token checks for the read-only chatbot catalog endpoint.

The token is mounted as a secret file. This module has no web-framework
dependency so its fail-closed behavior can be tested with the Python stdlib.
"""

from __future__ import annotations

import hmac
from pathlib import Path


AUTHENTICATED = "authenticated"
UNAUTHORIZED = "unauthorized"
NOT_CONFIGURED = "not_configured"

MIN_TOKEN_BYTES = 32
MAX_TOKEN_BYTES = 512

BOT_CATALOG_SERVICE_PATHS = frozenset({
    "/api/bot/catalog",
    "/api/bot/category-products",
    "/api/bot/normalization-index",
    "/api/bot/catalog-source",
    "/api/bot/panel-catalog/categories",
    "/api/bot/panel-catalog/products",
    "/api/bot/panel-catalog/alias-match",
})

# Temporary compatibility for a legacy bot instance that does not yet attach
# the service token. Keep this separate from the new source/projection routes.
BOT_CATALOG_LEGACY_GET_COMPAT_PATHS = frozenset({
    "/api/bot/catalog",
    "/api/bot/category-products",
    "/api/bot/normalization-index",
})

LEGACY_GET_COMPAT = "legacy_get_compat"


def catalog_service_request_status(
    path: str,
    method: str,
    authorization: str | None,
    token_file: str | None,
    *,
    legacy_get_compat_enabled: bool = False,
) -> str | None:
    """Classify the exact read-only chatbot routes handled by service auth.

    The opt-in compatibility mode permits an unauthenticated request only for
    the three established GET endpoints. A supplied Authorization header is
    always validated, even with the compatibility flag on. Other methods and
    routes continue through normal panel session/permission middleware.
    """
    if str(method or "").upper() != "GET" or path not in BOT_CATALOG_SERVICE_PATHS:
        return None
    if (
        legacy_get_compat_enabled
        and path in BOT_CATALOG_LEGACY_GET_COMPAT_PATHS
        and not str(authorization or "").strip()
    ):
        return LEGACY_GET_COMPAT
    return check_catalog_bearer(authorization, token_file)


def _read_service_token(token_file: str | None) -> bytes | None:
    path = str(token_file or "").strip()
    if not path:
        return None
    try:
        with Path(path).open("rb") as stream:
            raw = stream.read(MAX_TOKEN_BYTES + 1)
    except (OSError, ValueError):
        return None

    # Permit the conventional final newline in a mounted secret file, but no
    # spaces, embedded newlines, control characters, or unbounded files.
    token = raw.rstrip(b"\r\n")
    if len(raw) > MAX_TOKEN_BYTES or not MIN_TOKEN_BYTES <= len(token) <= MAX_TOKEN_BYTES:
        return None
    if any(byte < 0x21 or byte > 0x7E for byte in token):
        return None
    return token


def check_catalog_bearer(authorization: str | None, token_file: str | None) -> str:
    """Return an auth status without exposing secret contents or file errors."""
    expected = _read_service_token(token_file)
    if expected is None:
        return NOT_CONFIGURED

    header = str(authorization or "")
    scheme, separator, candidate = header.partition(" ")
    if not separator or scheme.lower() != "bearer" or not candidate or " " in candidate:
        return UNAUTHORIZED
    try:
        supplied = candidate.encode("ascii")
    except UnicodeEncodeError:
        return UNAUTHORIZED
    return AUTHENTICATED if hmac.compare_digest(supplied, expected) else UNAUTHORIZED
