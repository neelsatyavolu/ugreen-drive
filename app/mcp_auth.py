"""OAuth for the Claude connector: registered clients, consent requests and tokens.

The MCP SDK runs the protocol (PKCE, redirect and expiry checks); this module
stores the state. Only SHA-256 hashes of codes and tokens are kept. As in
cli_tokens, the NAS account is re-read on every use and must keep its uid.
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import urlencode, urlsplit

from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    AuthorizeError,
    OAuthAuthorizationServerProvider,
    RefreshToken,
    RegistrationError,
    TokenError,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from starlette.concurrency import run_in_threadpool

import cli_tokens
from config import get_settings
from fsops import as_root
from users import resolve_nas_user

READ = "drive:read"
CHANGE = "drive:change"
SCOPES = [READ, CHANGE]

ACCESS_PREFIX = "ugm_"
REFRESH_PREFIX = "ugr_"
CONNECTION_PREFIX = "mcp_"
CLAUDE_CALLBACK = "https://claude.ai/api/mcp/auth_callback"

REQUEST_TTL_S = 600
CODE_TTL_S = 60
ACCESS_TTL_S = 3600
IDLE_TTL_S = cli_tokens.IDLE_TTL_S
MAX_AGE_S = cli_tokens.MAX_AGE_S
TOUCH_INTERVAL_S = 60
UNUSED_CLIENT_TTL_S = 86400
# Two chats can refresh at the same moment; only a later replay looks like theft.
REUSE_GRACE_S = 60

_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS clients (id TEXT PRIMARY KEY, info TEXT, created_at REAL, approved INTEGER)",
    """CREATE TABLE IF NOT EXISTS requests (
        id_hash TEXT PRIMARY KEY, client_id TEXT, params TEXT, expires_at REAL)""",
    """CREATE TABLE IF NOT EXISTS codes (
        code_hash TEXT PRIMARY KEY, client_id TEXT, params TEXT, scopes TEXT,
        username TEXT, uid INTEGER, email TEXT, expires_at REAL)""",
    """CREATE TABLE IF NOT EXISTS connections (
        id TEXT PRIMARY KEY, client_id TEXT, username TEXT, uid INTEGER, email TEXT,
        scopes TEXT, resource TEXT, created_at REAL, last_used_at REAL, revoked_at REAL)""",
    """CREATE TABLE IF NOT EXISTS tokens (
        token_hash TEXT PRIMARY KEY, connection_id TEXT, kind TEXT, expires_at REAL, used_at REAL)""",
    """CREATE TABLE IF NOT EXISTS links (
        token_hash TEXT PRIMARY KEY, connection_id TEXT, kind TEXT, share TEXT, path TEXT,
        overwrite INTEGER, expires_at REAL)""",
)


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


@contextmanager
def _database() -> Iterator[sqlite3.Connection]:
    # as_root: see cli_tokens._database.
    with as_root():
        path = Path(get_settings().mcp_db_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        os.close(os.open(path, os.O_CREAT | os.O_RDWR, 0o600))
        conn = sqlite3.connect(path, timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                for statement in _SCHEMA:
                    conn.execute(statement)
                conn.execute("BEGIN IMMEDIATE")
                yield conn
        finally:
            conn.close()


def _purge(conn: sqlite3.Connection, now: float) -> None:
    """Drop what can no longer be used. Spent refresh tokens stay while their connection lives."""
    conn.execute("DELETE FROM requests WHERE expires_at <= ?", (now,))
    conn.execute("DELETE FROM codes WHERE expires_at <= ?", (now,))
    conn.execute("DELETE FROM clients WHERE approved = 0 AND created_at <= ?", (now - UNUSED_CLIENT_TTL_S,))
    conn.execute(
        "DELETE FROM connections WHERE revoked_at IS NOT NULL OR last_used_at <= ? OR created_at <= ?",
        (now - IDLE_TTL_S, now - MAX_AGE_S),
    )
    conn.execute("DELETE FROM tokens WHERE kind = 'access' AND expires_at <= ?", (now,))
    conn.execute("DELETE FROM tokens WHERE connection_id NOT IN (SELECT id FROM connections)")


def allowed_redirect(uri: str) -> bool:
    """Claude's own callback, or a loopback one for Claude Code. Nothing else may receive a code."""
    if uri == CLAUDE_CALLBACK:
        return True
    try:
        url = urlsplit(uri)
        port = url.port
    except ValueError:
        return False
    return (
        url.scheme == "http"
        and url.hostname in ("localhost", "127.0.0.1")
        and port is not None
        and url.username is None
        and url.path == "/callback"
        and not url.query
        and not url.fragment
    )


def _account_ok(row: Any) -> bool:
    """The NAS user still exists with the same uid, and a linked email is still theirs."""
    if cli_tokens._nas_account(row["username"], row["uid"]) is None:
        return False
    if not row["email"]:
        return True
    nas = resolve_nas_user(row["email"])
    return nas is not None and nas.username == row["username"] and nas.uid == row["uid"]


def _live(conn_row: Any, now: float) -> bool:
    return (
        conn_row is not None
        and conn_row["revoked_at"] is None
        and now - conn_row["last_used_at"] < IDLE_TTL_S
        and now - conn_row["created_at"] < MAX_AGE_S
        and _account_ok(conn_row)
    )


def _redirect(params: AuthorizationParams, **extra: str) -> str:
    query = {**extra, **({"state": params.state} if params.state is not None else {})}
    return f"{params.redirect_uri}?{urlencode(query)}"


# --- File links (mcp_files.py) ------------------------------------------------


def add_link(token: str, connection_id: str, kind: str, share: str, path: str, overwrite: bool, ttl_s: int) -> None:
    now = time.time()
    with _database() as conn:
        conn.execute("DELETE FROM links WHERE expires_at <= ?", (now,))
        conn.execute("INSERT INTO links VALUES (?, ?, ?, ?, ?, ?, ?)",
                     (_hash(token), connection_id, kind, share, path, int(overwrite), now + ttl_s))


def _link_owner(conn: sqlite3.Connection, connection_id: str, kind: str, resource: str) -> Any:
    owner = conn.execute("SELECT * FROM connections WHERE id = ?", (connection_id,)).fetchone()
    if not _live(owner, time.time()) or owner["resource"] != resource:
        return None
    return None if kind == "upload" and CHANGE not in owner["scopes"].split() else owner


def link_owner_ok(connection_id: str, kind: str, resource: str) -> bool:
    with _database() as conn:
        return _link_owner(conn, connection_id, kind, resource) is not None


def use_link(token: str, kind: str, resource: str) -> dict[str, Any] | None:
    """What a link allows, while its connection lives. An upload link is spent by this."""
    now = time.time()
    with _database() as conn:
        row = conn.execute("SELECT * FROM links WHERE token_hash = ? AND kind = ? AND expires_at > ?",
                           (_hash(token), kind, now)).fetchone()
        if row is None:
            return None
        if kind == "upload":
            conn.execute("DELETE FROM links WHERE token_hash = ?", (row["token_hash"],))
        owner = _link_owner(conn, row["connection_id"], kind, resource)
    if owner is None:
        return None
    account = cli_tokens._nas_account(owner["username"], owner["uid"])
    if account is None:
        return None
    return {"share": row["share"], "path": row["path"], "overwrite": bool(row["overwrite"]),
            "connection": row["connection_id"],
            "user": {"username": owner["username"], "uid": account.pw_uid, "gid": account.pw_gid}}


# --- Consent page ------------------------------------------------------------


def pending(request_id: str) -> AuthorizationParams | None:
    """The sign-in request behind a consent page, while it is still open."""
    with _database() as conn:
        row = conn.execute(
            "SELECT params FROM requests WHERE id_hash = ? AND expires_at > ?", (_hash(request_id), time.time())
        ).fetchone()
    return AuthorizationParams.model_validate_json(row["params"]) if row else None


def _take_request(conn: sqlite3.Connection, request_id: str) -> tuple[str, AuthorizationParams] | None:
    row = conn.execute(
        "DELETE FROM requests WHERE id_hash = ? RETURNING *", (_hash(request_id),)
    ).fetchone()
    if row is None or row["expires_at"] <= time.time():
        return None
    return row["client_id"], AuthorizationParams.model_validate_json(row["params"])


def approve(request_id: str, *, username: str, uid: int, email: str, change: bool) -> str | None:
    """Close the request with a one-time code. Returns where to send the browser."""
    if cli_tokens._nas_account(username, uid) is None:  # the session may outlive its NAS account
        return None
    code = secrets.token_urlsafe(32)
    with _database() as conn:
        taken = _take_request(conn, request_id)
        if taken is None:
            return None
        client_id, params = taken
        asked = params.scopes or SCOPES
        scopes = [READ] + ([CHANGE] if change and CHANGE in asked else [])
        conn.execute(
            "INSERT INTO codes VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (_hash(code), client_id, params.model_dump_json(), " ".join(scopes),
             username, uid, email or "", time.time() + CODE_TTL_S),
        )
        conn.execute("UPDATE clients SET approved = 1 WHERE id = ?", (client_id,))
    return _redirect(params, code=code)


def deny(request_id: str) -> str | None:
    with _database() as conn:
        taken = _take_request(conn, request_id)
    return _redirect(taken[1], error="access_denied") if taken else None


# --- Connections, shown with the other app sign-ins ---------------------------


def list_for(username: str) -> list[dict[str, Any]]:
    now = time.time()
    with _database() as conn:
        rows = conn.execute(
            """SELECT id, scopes, created_at, last_used_at FROM connections
               WHERE username = ? AND revoked_at IS NULL AND last_used_at > ? AND created_at > ?
               ORDER BY last_used_at DESC""",
            (username, now - IDLE_TTL_S, now - MAX_AGE_S),
        ).fetchall()
    return [
        {
            "id": row["id"],
            "device": "Claude (read and change)" if CHANGE in row["scopes"].split() else "Claude (read only)",
            "created_at": row["created_at"],
            "last_used_at": row["last_used_at"],
        }
        for row in rows
    ]


def revoke(connection_id: str, username: str) -> bool:
    with _database() as conn:
        cur = conn.execute(
            "UPDATE connections SET revoked_at = ? WHERE id = ? AND username = ? AND revoked_at IS NULL",
            (time.time(), connection_id, username),
        )
    return cur.rowcount > 0


# --- OAuth provider (called by the SDK) ---------------------------------------


def _add_tokens(conn: sqlite3.Connection, connection_id: str, scopes: str, now: float) -> OAuthToken:
    access = ACCESS_PREFIX + secrets.token_urlsafe(32)
    refresh = REFRESH_PREFIX + secrets.token_urlsafe(32)
    conn.executemany(
        "INSERT INTO tokens VALUES (?, ?, ?, ?, NULL)",
        [
            (_hash(access), connection_id, "access", now + ACCESS_TTL_S),
            (_hash(refresh), connection_id, "refresh", now + MAX_AGE_S),
        ],
    )
    return OAuthToken(access_token=access, token_type="Bearer", expires_in=ACCESS_TTL_S,
                      refresh_token=refresh, scope=scopes)


def _find_token(conn: sqlite3.Connection, token: str, kind: str) -> tuple[Any, Any]:
    row = conn.execute("SELECT * FROM tokens WHERE token_hash = ? AND kind = ?", (_hash(token), kind)).fetchone()
    if row is None:
        return None, None
    return row, conn.execute("SELECT * FROM connections WHERE id = ?", (row["connection_id"],)).fetchone()


class Provider(OAuthAuthorizationServerProvider[AuthorizationCode, RefreshToken, AccessToken]):
    """Issues tokens for one address: `resource` is this drive's `/mcp` URL."""

    def __init__(self, resource: str, consent_url: str):
        self.resource = resource
        self.consent_url = consent_url

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        def read() -> OAuthClientInformationFull | None:
            with _database() as conn:
                row = conn.execute("SELECT info FROM clients WHERE id = ?", (client_id,)).fetchone()
            return OAuthClientInformationFull.model_validate_json(row["info"]) if row else None

        return await run_in_threadpool(read)

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        uris = [str(uri) for uri in client_info.redirect_uris or []]
        if not uris or not all(allowed_redirect(uri) for uri in uris):
            raise RegistrationError("invalid_redirect_uri", "Only Claude can connect to this drive")

        def write() -> None:
            now = time.time()
            with _database() as conn:
                _purge(conn, now)
                conn.execute("INSERT INTO clients VALUES (?, ?, ?, 0)",
                             (client_info.client_id, client_info.model_dump_json(), now))

        await run_in_threadpool(write)

    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        if params.resource is not None and params.resource.rstrip("/") != self.resource:
            raise AuthorizeError("invalid_target", "That isn't this drive's address")
        # Bound now, so a code can't follow the drive to a new public address.
        params = params.model_copy(update={"resource": self.resource})
        request_id = secrets.token_urlsafe(32)

        def write() -> None:
            now = time.time()
            with _database() as conn:
                _purge(conn, now)
                conn.execute("INSERT INTO requests VALUES (?, ?, ?, ?)",
                             (_hash(request_id), client.client_id, params.model_dump_json(), now + REQUEST_TTL_S))

        await run_in_threadpool(write)
        return f"{self.consent_url}?{urlencode({'request': request_id})}"

    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> AuthorizationCode | None:
        def take() -> AuthorizationCode | None:
            # Any attempt burns the code, as in cli_tokens.redeem_code.
            with _database() as conn:
                row = conn.execute(
                    "DELETE FROM codes WHERE code_hash = ? RETURNING *", (_hash(authorization_code),)
                ).fetchone()
            if row is None or row["expires_at"] <= time.time() or row["client_id"] != client.client_id:
                return None
            if not _account_ok(row):
                return None
            params = AuthorizationParams.model_validate_json(row["params"])
            if params.resource != self.resource:
                return None
            return AuthorizationCode(
                code=authorization_code,
                scopes=row["scopes"].split(),
                expires_at=row["expires_at"],
                client_id=row["client_id"],
                code_challenge=params.code_challenge,
                redirect_uri=params.redirect_uri,
                redirect_uri_provided_explicitly=params.redirect_uri_provided_explicitly,
                resource=self.resource,
                subject=json.dumps([row["username"], row["uid"], row["email"]]),
            )

        return await run_in_threadpool(take)

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode
    ) -> OAuthToken:
        username, uid, email = json.loads(authorization_code.subject or "[]")
        scopes = " ".join(authorization_code.scopes)

        def write() -> OAuthToken:
            now = time.time()
            connection_id = CONNECTION_PREFIX + secrets.token_hex(8)
            with _database() as conn:
                conn.execute(
                    "INSERT INTO connections VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)",
                    (connection_id, client.client_id, username, uid, email, scopes, self.resource, now, now),
                )
                return _add_tokens(conn, connection_id, scopes, now)

        return await run_in_threadpool(write)

    async def load_refresh_token(self, client: OAuthClientInformationFull, refresh_token: str) -> RefreshToken | None:
        def read() -> RefreshToken | None:
            now = time.time()
            with _database() as conn:
                row, link = _find_token(conn, refresh_token, "refresh")
                if row is None or link is None or link["client_id"] != client.client_id:
                    return None
                if row["used_at"] is not None:
                    if now - row["used_at"] > REUSE_GRACE_S:
                        conn.execute("UPDATE connections SET revoked_at = ? WHERE id = ?", (now, link["id"]))
                    return None
            if not _live(link, now) or link["resource"] != self.resource:
                return None
            return RefreshToken(token=refresh_token, client_id=link["client_id"], scopes=link["scopes"].split(),
                                expires_at=int(row["expires_at"]), resource=link["resource"])

        return await run_in_threadpool(read)

    async def exchange_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: RefreshToken, scopes: list[str]
    ) -> OAuthToken:
        def write() -> OAuthToken:
            now = time.time()
            with _database() as conn:
                row, link = _find_token(conn, refresh_token.token, "refresh")
                if row is None or row["used_at"] is not None or not _live(link, now):
                    raise TokenError("invalid_grant", "refresh token does not exist")
                conn.execute("UPDATE tokens SET used_at = ? WHERE token_hash = ?", (now, row["token_hash"]))
                conn.execute("UPDATE connections SET last_used_at = ? WHERE id = ?", (now, link["id"]))
                # A connection keeps the access its owner approved; a narrower request isn't tracked.
                return _add_tokens(conn, link["id"], link["scopes"], now)

        return await run_in_threadpool(write)

    async def load_access_token(self, token: str) -> AccessToken | None:
        if not token.startswith(ACCESS_PREFIX):
            return None

        def read() -> AccessToken | None:
            now = time.time()
            with _database() as conn:
                row, link = _find_token(conn, token, "access")
                if row is None or row["expires_at"] <= now or not _live(link, now):
                    return None
                if now - link["last_used_at"] >= TOUCH_INTERVAL_S:
                    conn.execute("UPDATE connections SET last_used_at = ? WHERE id = ?", (now, link["id"]))
            account = cli_tokens._nas_account(link["username"], link["uid"])
            if account is None:
                return None
            return AccessToken(
                token=token, client_id=link["client_id"], scopes=link["scopes"].split(),
                expires_at=int(row["expires_at"]), resource=link["resource"], subject=link["username"],
                claims={"username": link["username"], "uid": account.pw_uid, "gid": account.pw_gid,
                        "connection": link["id"]},
            )

        return await run_in_threadpool(read)

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        """Either token ends the whole connection."""
        def write() -> None:
            with _database() as conn:
                conn.execute(
                    """UPDATE connections SET revoked_at = ? WHERE revoked_at IS NULL AND id =
                       (SELECT connection_id FROM tokens WHERE token_hash = ?)""",
                    (time.time(), _hash(token.token)),
                )

        await run_in_threadpool(write)
