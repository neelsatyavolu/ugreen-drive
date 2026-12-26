# Claude connector (MCP) Implementation Plan

**Goal:** People can use their drive from claude.ai through an OAuth-protected `/mcp` endpoint.

**Architecture:** The official MCP SDK serves `/mcp` and the OAuth routes inside the main app process. The drive supplies the OAuth provider, the consent page and the tools.

**Tech stack:** FastAPI, `mcp` 2.4.1, `pypdf` 7.4.2, SQLite, plain ES modules.

**Spec:** `docs/superpowers/specs/2026-12-26-mcp-connector-design.md`

## Global constraints

- Public repo: fictional names and hosts only.
- File access only through `fsops` inside `as_user`; never personal folders or `#recycle`.
- `ugm_` tokens work only on `/mcp`; `ugd_` tokens never do.
- Off by default; off means 404.

## Review focus

- Two chats refresh the same token at once: the connection survives.
- The public address changes while connected: old tokens stop working.
- A path reaches `#recycle` through `./`, `//` or a symlink: refused.
- A share the user can't open is named: refused, never swapped for the default share.
- A text chunk ends in the middle of a UTF-8 character: nothing is lost.

## Tasks

- [x] **1. Tokens and OAuth provider.** `app/mcp_auth.py`, `tests/test_mcp_auth.py`. Produces `Provider(resource)`, `pending(request_id)`, `approve(request_id, user, scopes)`, `deny(request_id)`, `list_for(username)`, `revoke(connection_id, username)`.
- [x] **2. Tools.** `app/mcp_tools.py`, `tests/test_mcp_tools.py`. Produces `register(server)`.
- [x] **3. Endpoint, consent routes and setting.** `app/mcp_server.py`, `main.py`, `runtime_settings.py`, `config.py`, `tests/test_mcp_server.py`. Full flow over HTTP, on/off, rate limits.
- [x] **4. UI.** `mcp-authorize.html`, `mcp-authorize.js`, Settings switch, sign-in list. Checked at 1440, 1000 and 390 px in both themes.
- [x] **5. Docs and end-to-end.** README, ARCHITECTURE, AGENTS; SDK client against the dev server; all test suites.
