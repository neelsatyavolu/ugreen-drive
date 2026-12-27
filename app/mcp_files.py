"""Whole files in and out of the Claude connector, through short-lived links.

Claude's own file transfers only work for connectors in Anthropic's directory,
so a tool hands Claude a link instead: it fetches or sends the bytes from its
sandbox, or passes the link on to the person. A link names one file, belongs to
the connection that asked for it, and is checked again when it is used.
"""
from __future__ import annotations

import secrets
import time
from typing import Annotated, Any, Iterator
from urllib.parse import urlencode

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations
from pydantic import Field

import mcp_auth
import mcp_tools
from fsops import AuthorizedFile, FSError, open_for_download, write_upload_stream
from mcp_tools import ItemPath, Share

LINK_TTL_S = 600
UPLOAD_MAX_BYTES = 100_000_000  # Cloudflare refuses larger request bodies on most plans
ROUTE = "/api/mcp/files/"


def _link(kind: str, share: str, path: str, overwrite: bool = False) -> tuple[str, str]:
    """(link, the drive's public address) for the calling connection."""
    access = get_access_token()
    assert access is not None and access.claims is not None and access.resource is not None  # _tool checked the sign-in
    token = secrets.token_urlsafe(32)
    mcp_auth.add_link(token, access.claims["connection"], kind, share.strip(), path, overwrite, LINK_TTL_S)
    base = access.resource.removesuffix("/mcp")
    return f"{base}{ROUTE}{token}", base


@mcp_tools.tool()
def get_download_link(share: Share, path: ItemPath) -> dict[str, Any]:
    """Get a link to download one file of any type or size, unchanged. It works for 10 minutes without signing in.

    Fetch it with curl if you can run code with network access to this address. Otherwise give the link to the
    person who asked. Never send it anywhere else.
    """
    user = mcp_tools.signed_in()
    with mcp_tools.open_share(share, user):
        rel = mcp_tools.safe_path(path)
        file = open_for_download(rel, user["uid"], user["gid"])
        name, size = file.name, file.stat.st_size
        file.close()
    url, _ = _link("download", share, rel)
    return {"name": name, "size": size, "url": url, "expires_in_seconds": LINK_TTL_S}


@mcp_tools.tool(change=True)
def get_upload_link(
    share: Share,
    path: ItemPath,
    overwrite: Annotated[bool, Field(description="Replace the file if it exists. Its old contents are lost.")] = False,
) -> dict[str, Any]:
    """Get a link to save one file of any type (up to 100 MB) at this path. It works once, within 10 minutes.

    Send the file with `curl -T <file> <url>` if you can run code with network access to this address. Otherwise
    give the person folder_url, where they can sign in and add the file themselves. For plain text, write_text_file
    is simpler.
    """
    user = mcp_tools.signed_in(change=True)
    with mcp_tools.open_share(share, user, change=True):
        parent, name = mcp_tools.split_path(path)
        rel = mcp_tools.upload_target(f"{parent}/{name}", user, overwrite)
    url, base = _link("upload", share, rel, overwrite)
    folder = urlencode({"share": share.strip(), "path": parent})
    return {"path": rel, "url": url, "method": "PUT", "max_bytes": UPLOAD_MAX_BYTES,
            "expires_in_seconds": LINK_TTL_S, "folder_url": f"{base}/open?{folder}"}


def _use(token: str, kind: str, resource: str) -> dict[str, Any]:
    link = mcp_auth.use_link(token, kind, resource)
    if link is None:
        raise FSError("This link has expired or was already used", 404)
    return link


def _unmoved(path: str) -> str:
    """The link's path, unless a symlink put there since now leads to another file."""
    if mcp_tools.safe_path(path) != path:
        raise FSError("That file has moved. Ask for a new link.", 409)
    return path


def open_download(token: str, resource: str) -> AuthorizedFile:
    link = _use(token, "download", resource)
    user = link["user"]
    with mcp_tools.open_share(link["share"], user):
        return open_for_download(_unmoved(link["path"]), user["uid"], user["gid"])


def save_upload(token: str, resource: str, chunks: Iterator[bytes], size: int | None) -> dict[str, Any]:
    if size is not None and size > UPLOAD_MAX_BYTES:
        raise FSError("Files are limited to 100 MB here", 413)
    link = _use(token, "upload", resource)
    user = link["user"]

    def still_allowed() -> Iterator[bytes]:
        """The bytes, then a last check: access may have ended while a slow upload ran."""
        yield from chunks
        if not mcp_auth.link_owner_ok(link["connection"], "upload", resource):
            raise FSError("This connection has ended", 403)
        with mcp_tools.open_share(link["share"], user, change=True):
            _unmoved(link["path"])

    with mcp_tools.open_share(link["share"], user, change=True):
        # Already a real path: split_path would trim spaces that belong to the name.
        parent, _, name = mcp_tools.upload_target(_unmoved(link["path"]), user, link["overwrite"]).rpartition("/")
        return mcp_tools.brief(write_upload_stream(
            parent, name, still_allowed(), user["uid"], user["gid"], max_bytes=UPLOAD_MAX_BYTES,
            expected_bytes=size, expect_mtime_ns=None if link["overwrite"] else -1,
        ))


def register(server: MCPServer) -> None:
    for fn, title, hints in (
        (get_download_link, "Get a download link", ToolAnnotations(read_only_hint=True, open_world_hint=False)),
        (get_upload_link, "Get an upload link",
         ToolAnnotations(read_only_hint=False, destructive_hint=True, open_world_hint=False)),
    ):
        server.tool(name=fn.__name__, title=title, annotations=hints, structured_output=False)(fn)
