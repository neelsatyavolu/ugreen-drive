"""Short-lived bearer tokens that give a browser a second connection for bulk bytes.

A browser sends every same-origin request with cookies over one HTTP/2
connection, which through Cloudflare tops out well below the line (measured
2026-11-29: ~450 Mbps on one connection vs ~730 on two). Requests made with
`credentials: "omit"` use a separate connection pool, so the page mints one
of these with its cookie and sends half of a large transfer's pieces without
cookies, authenticated by this token.

The token is an HMAC-signed copy of the session's identity, valid for TTL_S
and only on BULK_PATHS (see main._require_user): pure bytes in and out, each
still checked against the user's NAS permissions. Signed, not encrypted: it
carries only who the holder already is.
"""

from __future__ import annotations

from typing import Any

from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

PREFIX = "ift_"
TTL_S = 15 * 60

# Endpoints a transfer token may call: the byte bodies of downloads and
# chunked uploads, and the speed test that measures them. Starting, finishing
# or listing anything still needs the cookie.
BULK_PATHS = frozenset({
    "/api/download",
    "/api/upload/chunk",
    "/api/speedtest/download",
    "/api/speedtest/upload",
})

_IDENTITY = ("email", "name", "username", "uid", "gid")


def _serializer(secret: str) -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(secret, salt="transfer-token")


def mint(secret: str, user: dict[str, Any]) -> str:
    """A token for the cookie session's user."""
    return PREFIX + _serializer(secret).dumps({k: user.get(k) for k in _IDENTITY})


def verify(secret: str, token: str) -> dict[str, Any] | None:
    """The token's user (marked transfer_token), or None if it isn't a valid, current one."""
    if not token.startswith(PREFIX):
        return None
    try:
        data = _serializer(secret).loads(token[len(PREFIX):], max_age=TTL_S)
    except (BadSignature, SignatureExpired):
        return None
    if not isinstance(data, dict):
        return None
    try:
        uid, gid = int(data["uid"]), int(data["gid"])
    except (KeyError, TypeError, ValueError):
        return None
    username = data.get("username")
    # Same floor as every sign-in path: only NAS users (uid >= 1000).
    if uid < 1000 or not isinstance(username, str) or not username:
        return None
    return {
        "email": data.get("email"),
        "name": data.get("name"),
        "username": username,
        "uid": uid,
        "gid": gid,
        "transfer_token": True,
    }
