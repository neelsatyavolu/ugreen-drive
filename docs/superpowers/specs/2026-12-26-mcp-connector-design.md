# Claude connector (MCP): design

Status: approved 2026-12-26.

## Intent

Let someone use their drive from claude.ai, including the desktop and phone apps: ask Claude to find a file, read it, and save or organize files. It ships as part of ugreen-drive, so any install with a public HTTPS address can turn it on.

## Goals

- Add `https://drive.example.com/mcp` as a custom connector in claude.ai, sign in to the drive, choose an access level, done.
- Claude acts as the NAS user who approved it, with that user's permissions and nothing more.
- Off until a NAS administrator turns it on. Updating never opens a new endpoint.
- No new container, compose setting or service.

## Non-goals

- Delete, share links, admin settings, personal folders, binary uploads.
- A listing in Claude's connector directory.
- A local `ugd mcp` command.

## Anti-goals

- An app token (`ugd_`) that works on `/mcp`, or an MCP token that works on `/api/*`.
- A tool that overwrites or removes a file without being asked to.
- Weakening the current sign-in, cross-site or path checks.

## Approaches

| Approach | Trade-off |
|---|---|
| **A. OAuth inside the drive (chosen)** | Each person signs in as themselves; short-lived access tokens; no keys to copy. Most work. |
| B. API key in a request header | Reuses the token store, but one long-lived key gives access until it expires or is revoked, and people must copy it by hand. |
| C. Separate Cloudflare Worker | Keeps OAuth off the NAS, but adds a second system holding file access, and only helps Cloudflare users. |

A was picked for per-person sign-in and because it works for every install.

## Design

### Server

`mcp` (official Python SDK) is added to `app/requirements.txt`. Version 2.4.1 installs next to the current FastAPI, Starlette and uvicorn pins. It serves stateless Streamable HTTP at `/mcp` from the main app process, plus:

- `/.well-known/oauth-protected-resource/mcp` and `/.well-known/oauth-authorization-server`
- `/authorize`, `/token`, `/register`, `/revoke`

These are registered before the catch-all page route. The SDK fixes its URLs when it is built, but the public address can change in Settings, so the MCP app is rebuilt when that address or the on/off switch changes. When the connector is off, all of these paths return 404.

New modules keep `main.py` from growing: `app/mcp_auth.py` (OAuth provider and token store), `app/mcp_tools.py` (tools), `app/mcp_server.py` (wiring).

### Signing in

1. Claude registers itself (dynamic client registration; the SDK has no support for client ID metadata documents). Only these redirect addresses are accepted: `https://claude.ai/api/mcp/auth_callback`, and `localhost` or `127.0.0.1` at `/callback` on any port, for Claude Code.
2. `/authorize` stores the request for 10 minutes and opens a consent page on the drive. Someone who isn't signed in signs in first, with any method the drive has on.
3. The page shows the NAS user, where access is being sent (`claude.ai` or "an app on this computer"), and two choices: **Read only** (preselected) and **Read and change**.
4. Approving needs the browser cookie session and a same-origin POST, as `/api/cli/authorize` does. The page's CSP `form-action` must allow the redirect target.

The code lasts 60 seconds, works once, and is bound to PKCE S256, the client, the redirect address and the `/mcp` resource.

### Tokens

Stored as SHA-256 hashes in SQLite under `/config`, following `cli_tokens.py`.

- Access token (`ugm_`): 1 hour, valid only on `/mcp`.
- Refresh token (`ugr_`): replaced on every use. Reusing an old one ends the connection, except in the first minute, when it is only refused (two chats can refresh at once). Failures return `invalid_grant`.
- A connection ends after 30 days unused or 90 days in total, the same as app sign-ins.
- Every request rechecks the NAS account (same uid) and, for Google or email sign-ins, that the email is still linked.
- `/token` and `/register` are rate limited per IP. Unused registrations are deleted after a day.

Connections appear in the existing list of app sign-ins, labelled "Claude" with their access level, and can be revoked there. Turning the connector off stops access at once.

### Tools

Every tool takes a `share` from `list_drives`, runs in a worker thread, and uses `fsops` inside `as_user`. Personal folders are never listed or accepted, even when unlocked.

| Tool | Scope | Does |
|---|---|---|
| `list_drives` | read | Shared folders this user can open |
| `list_folder` | read | Names, sizes and dates, in pages |
| `search_files` | read | The drive's existing name search |
| `read_file` | read | Text, PDF text or an image |
| `write_text_file` | change | Saves UTF-8 text up to 1 MB. Refuses an existing file unless `overwrite` is true |
| `create_folder` | change | Creates one folder |
| `rename_item` | change | Renames; refuses a name that is taken |
| `move_item` | change | Moves; refuses to replace anything |

- `read_file` returns at most 100,000 characters per call and says how to get the next part (claude.ai's limit is about 150,000). PDF text uses `pypdf`; a scanned PDF returns a message that it has no text. Images are scaled down to 1568 px. Other types return details only.
- PDFs over 50 MB and images over 50 MB are refused, so one request can't exhaust the NAS.
- PDFs are parsed in a child process as the NAS user, limited to 30 seconds and 1 GB.
- Change tools also need UGOS write permission on the share, since file modes can be looser than it.
- `#recycle` is refused by every tool. Without that, a move into it would be a delete.
- Read tools are marked read-only and `write_text_file` is marked destructive, so Claude can ask before using it.
- Errors are the short `FSError` messages; no host paths.
- Changes are logged with user, tool and result, not file names or contents.

### Settings

Settings gets a "Claude connector" switch, saved as `mcp_enabled` (`1`, or `0` so it also overrides an env default) in `EDITABLE_FIELDS`. It shows the address to copy into claude.ai. Without an HTTPS public address the switch is unavailable and says why.

## Known risks

- **Instructions hidden in files.** A file Claude reads could try to steer it. Leaving out delete and share links, plus the read-only default, limits the damage. With "Read and change", Claude can still be steered into moving or overwriting files.
- **File contents go to Anthropic** when Claude reads them. The consent page says so.
- **Cloudflare bot rules** could block Claude's servers. This gets checked on a real install; the README will say what to allow if needed.

## Verification

- `pytest`: full OAuth flow; wrong PKCE, redirect, client and resource; expired and reused codes; refresh rotation and reuse; revoked, unlinked and removed users; each token type refused on the other's routes; off means 404.
- `pytest`: each tool, plus `..`, symlinks, `#recycle`, personal folders, taken names, and change tools called with a read-only token.
- The official SDK client connects and calls tools against the dev server.
- Consent page and Settings at 1440, 1000 and phone widths, in both themes.
- Last: a real claude.ai connection against an updated install.

## Left to the builder

Database layout, exact wording, tool descriptions, page size for listings, and rate-limit numbers.
