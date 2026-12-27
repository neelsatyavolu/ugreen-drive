"""The Claude connector: serves /mcp and its OAuth routes from the main app.

The SDK fixes its URLs when it is built, but an admin can change the public
address or the on/off switch at any time. So one Connector sits on the routes
and rebuilds the SDK app when either changes. Off means 404.
"""
from __future__ import annotations

import asyncio
import time

from mcp.server.auth.provider import ProviderTokenVerifier
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

import mcp_auth
import mcp_files
import mcp_tools
import runtime_settings
from config import Settings

# `.well-known` as a whole: Claude probes several names there, and the page
# route would answer them with HTML.
PATHS = ("/mcp", "/authorize", "/token", "/register", "/revoke", "/.well-known/{name:path}")
CONSENT_PATH = "/mcp/authorize"

_WINDOW_S = 300.0
# Per IP and window. Token calls count only when they fail.
_LIMITS = {"/register": 20, "/authorize": 60, "/token": 30}


def enabled(settings: Settings) -> bool:
    return settings.mcp_enabled == "1" and runtime_settings.mcp_available(settings)


def build(public_url: str) -> Starlette:
    resource = f"{public_url}/mcp"
    provider = mcp_auth.Provider(resource, public_url + CONSENT_PATH)
    server = MCPServer(
        name="ugreen-drive",
        title="Drive",
        instructions=mcp_tools.INSTRUCTIONS,
        auth_server_provider=provider,
        auth=AuthSettings(
            issuer_url=public_url,
            resource_server_url=resource,
            validate_token_resource=True,
            required_scopes=[mcp_auth.READ],
            scopes_supported=mcp_auth.SCOPES,
            client_registration_options=ClientRegistrationOptions(
                enabled=True, valid_scopes=mcp_auth.SCOPES, default_scopes=mcp_auth.SCOPES
            ),
            revocation_options=RevocationOptions(enabled=True),
        ),
        log_level=None,
    )
    mcp_tools.register(server)
    mcp_files.register(server)
    return server.streamable_http_app(
        stateless_http=True,
        json_response=True,
        # Every call needs a bearer token, which a rebound DNS name can't supply.
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )


class Connector:
    """ASGI endpoint for PATHS."""

    def __init__(self, settings: Settings):
        self._settings = settings
        self._lock = asyncio.Lock()
        self._url: str | None = None
        self._app: ASGIApp | None = None
        self._stop: asyncio.Event | None = None
        self._task: asyncio.Task[None] | None = None
        self.hits: dict[tuple[str, str], list[float]] = {}

    async def _current(self) -> ASGIApp | None:
        url = self._settings.public_base_url.rstrip("/") if enabled(self._settings) else None
        if url == self._url:
            return self._app
        async with self._lock:
            if url != self._url:
                await self._shut()
                if url is not None:
                    await self._start(url)
                self._url = url
        return self._app

    async def _start(self, url: str) -> None:
        app = build(url)
        ready: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        stop = asyncio.Event()

        async def run() -> None:
            # The session manager's task group must open and close in one task.
            try:
                async with app.router.lifespan_context(app):
                    ready.set_result(None)
                    await stop.wait()
            except Exception as e:
                if ready.done():
                    raise
                ready.set_exception(e)

        self._task = asyncio.create_task(run())
        await ready
        self._app, self._stop = app, stop

    async def _shut(self) -> None:
        if self._task is not None and self._stop is not None:
            self._stop.set()
            await self._task
        self._app = self._task = self._stop = self._url = None

    async def aclose(self) -> None:
        async with self._lock:
            await self._shut()

    def _recent(self, key: tuple[str, str], now: float) -> list[float]:
        recent = [t for t in self.hits.get(key, []) if now - t < _WINDOW_S]
        if recent:
            self.hits[key] = recent
        else:
            self.hits.pop(key, None)
        return recent

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        app = await self._current()
        if app is None:
            await JSONResponse({"detail": "Not Found"}, status_code=404)(scope, receive, send)
            return
        path = scope["path"]
        limit = _LIMITS.get(path)
        if limit is None:
            await app(scope, receive, send)
            return
        now = time.time()
        key = (path, (scope.get("client") or ("unknown",))[0])
        if len(self._recent(key, now)) >= limit:
            await JSONResponse(
                {"error": "temporarily_unavailable", "error_description": "Too many attempts. Try again in a few minutes."},
                status_code=429,
                headers={"Retry-After": str(int(_WINDOW_S))},
            )(scope, receive, send)
            return

        async def counted(message: Message) -> None:
            if message["type"] == "http.response.start" and (path != "/token" or message["status"] >= 400):
                self.hits.setdefault(key, []).append(now)
            await send(message)

        await app(scope, receive, counted)
