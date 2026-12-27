"""Transfer tokens: a second browser connection for bulk bytes.

The page asks for a short-lived token with its cookie, then sends half of a
large transfer's pieces with `credentials: "omit"` and the token as a bearer,
so the browser opens a second HTTP/2 connection. The token only works on the
bulk byte endpoints.
"""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
import main  # noqa: E402
import transfer_tokens  # noqa: E402

ORIGIN = "https://drive.example.com"
USER = {"email": "alex@example.org", "name": "Alex", "picture": None,
        "username": "alex", "uid": 1001, "gid": 100}
SECRET = "s" * 48


@pytest.fixture
def session():
    return {"user": dict(USER)}


@pytest.fixture
def client(tmp_path, monkeypatch, session):
    monkeypatch.setattr(main.settings, "public_base_url", ORIGIN)

    def session_user(request):
        if session["user"] is None:
            raise HTTPException(status_code=401, detail="Not authenticated")
        return session["user"]

    monkeypatch.setattr(main, "_require_session_user", session_user)
    monkeypatch.setattr(main, "_pwd_user", lambda name: SimpleNamespace(pw_name=name, pw_uid=USER["uid"], pw_gid=100))
    share_root = tmp_path / "share"
    share_root.mkdir()
    monkeypatch.setattr(main, "share_path", lambda share: share_root)
    monkeypatch.setattr(main, "normalize_share_for_user", lambda requested, *a: requested or "Documents")
    return TestClient(main.app, base_url=ORIGIN)


def mint(client) -> str:
    r = client.post("/api/transfer-token", headers={"Origin": ORIGIN})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["token"].startswith(transfer_tokens.PREFIX)
    assert body["expires_in"] == transfer_tokens.TTL_S
    return body["token"]


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_session_mints_a_token(client):
    mint(client)


def test_minting_needs_a_cookie_session(client, session):
    session["user"] = None
    assert client.post("/api/transfer-token", headers={"Origin": ORIGIN}).status_code == 401


def test_a_transfer_token_cannot_mint_another(client, session):
    token = mint(client)
    session["user"] = None  # only the bearer is left
    assert client.post("/api/transfer-token", headers=bearer(token)).status_code == 401


def test_minting_refuses_any_bearer_even_with_a_cookie(client):
    # A bearer request skips the cross-site write check, so it must not mint from the cookie.
    for auth in ("Bearer ift_x", "Bearer ifd_cli", "Bearer "):
        r = client.post("/api/transfer-token", headers={"Origin": ORIGIN, "Authorization": auth})
        assert r.status_code == 401, auth


def test_minting_is_refused_cross_site(client):
    r = client.post("/api/transfer-token", headers={"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"})
    assert r.status_code == 403


def test_token_works_on_bulk_endpoints(client, session):
    token = mint(client)
    session["user"] = None  # the omit-credentials connection has no cookie
    r = client.get("/api/speedtest/download", params={"size": 65536}, headers=bearer(token))
    assert r.status_code == 200 and len(r.content) == 65536
    r = client.post("/api/speedtest/upload", content=b"x" * 1000, headers=bearer(token))
    assert r.status_code == 200 and r.json() == {"received": 1000}


@pytest.mark.parametrize("method,path,form", [
    ("GET", "/api/files", None),
    ("GET", "/api/search?q=a", None),
    ("POST", "/api/upload/init", {"name": "a.bin", "size": "100"}),
    ("POST", "/api/upload/complete", {"upload_id": "x" * 32}),
    ("POST", "/api/delete", {"path": "a.bin"}),
    ("POST", "/api/cli/lan-token", None),
])
def test_token_is_refused_everywhere_else(client, session, method, path, form):
    token = mint(client)
    session["user"] = None
    r = client.request(method, path, headers=bearer(token), data=form)
    assert r.status_code == 401


def test_tampered_token_is_refused(client, session):
    token = mint(client)
    session["user"] = None
    bad = token[:-2] + ("AA" if not token.endswith("AA") else "BB")
    assert client.get("/api/speedtest/download", params={"size": 65536}, headers=bearer(bad)).status_code == 401


def test_expired_token_is_refused(client, session, monkeypatch):
    token = mint(client)
    session["user"] = None
    monkeypatch.setattr(transfer_tokens, "TTL_S", -1)
    assert client.get("/api/speedtest/download", params={"size": 65536}, headers=bearer(token)).status_code == 401


def test_token_carries_identity_not_session_extras():
    token = transfer_tokens.mint(SECRET, {**USER, "picture": "https://example.org/p.png", "share": "x"})
    user = transfer_tokens.verify(SECRET, token)
    assert user == {"email": USER["email"], "name": USER["name"], "username": "alex",
                    "uid": 1001, "gid": 100, "transfer_token": True}


def test_other_secret_or_lan_token_is_not_a_transfer_token():
    token = transfer_tokens.mint(SECRET, USER)
    assert transfer_tokens.verify("t" * 48, token) is None
    assert transfer_tokens.verify(SECRET, "ifl_" + token[len(transfer_tokens.PREFIX):]) is None


def test_system_uid_is_refused():
    token = transfer_tokens.mint(SECRET, {**USER, "uid": 0})
    assert transfer_tokens.verify(SECRET, token) is None


def test_download_uses_the_token_user_and_never_writes_the_session(client, session, monkeypatch):
    seen = {}

    def fake_open(path, uid, gid):
        seen.update(path=path, uid=uid, gid=gid)
        raise main.FSError("Not found", 404)

    monkeypatch.setattr(main, "open_for_download", fake_open)
    token = mint(client)
    session["user"] = None
    r = client.get("/api/download", params={"path": "clip.mov"},
                   headers={**bearer(token), "X-Drive-Share": "Other"})
    assert r.status_code == 404  # authenticated; the fake file is missing
    assert (seen["path"], seen["uid"], seen["gid"]) == ("clip.mov", 1001, 100)
    assert "set-cookie" not in r.headers
