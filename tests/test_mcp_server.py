"""The Claude connector over HTTP: sign-in, tokens, revoking, on/off."""
import base64
import hashlib
import json
import pwd
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
import cli_tokens  # noqa: E402
import main  # noqa: E402
import mcp_auth  # noqa: E402
import mcp_files  # noqa: E402
import mcp_tools  # noqa: E402
import runtime_settings  # noqa: E402

ORIGIN = "https://drive.example.com"
MCP = ORIGIN + "/mcp"
CALLBACK = "https://claude.ai/api/mcp/auth_callback"
VERIFIER = "v" * 50
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).rstrip(b"=").decode()


@pytest.fixture
def world(tmp_path, monkeypatch):
    """Mutable test world: who is signed in, which NAS accounts exist, what time it is."""
    state = {"user": {"email": "", "username": "alex", "uid": 1001, "gid": 100},
             "accounts": {"alex": 1001}, "skew": 0.0}
    monkeypatch.setenv("CLI_TOKENS_DB_PATH", str(tmp_path / "cli.sqlite3"))
    monkeypatch.setenv("MCP_DB_PATH", str(tmp_path / "mcp.sqlite3"))
    main.get_settings.cache_clear()

    def getpwnam(name):
        return pwd.struct_passwd((name, "x", state["accounts"][name], 100, "", "/", "/bin/sh"))

    def session_user(request):
        if state["user"] is None:
            raise HTTPException(status_code=401, detail="Not authenticated")
        return state["user"]

    class Clock:
        real = staticmethod(__import__("time").time)

        def time(self):
            return self.real() + state["skew"]

    monkeypatch.setattr(cli_tokens.pwd, "getpwnam", getpwnam)
    monkeypatch.setattr(mcp_auth, "time", Clock())
    monkeypatch.setattr(main, "_require_session_user", session_user)
    share = tmp_path / "share"
    share.mkdir()
    (share / "notes.txt").write_text("hello")
    monkeypatch.setattr(mcp_tools, "share_path", lambda s: share)
    monkeypatch.setattr(mcp_tools, "list_shares_for_user", lambda *a: [{"id": "Documents", "can_read": True, "can_write": True}])
    monkeypatch.setattr(mcp_tools, "normalize_share_for_user", lambda s, *a: "Documents")
    monkeypatch.setattr(main, "share_path", lambda s: share)
    monkeypatch.setattr(main, "normalize_share_for_user", lambda s, *a: "Documents")
    return state


@pytest.fixture
def client(world, monkeypatch):
    monkeypatch.setattr(main.settings, "public_base_url", ORIGIN)
    monkeypatch.setattr(main.settings, "mcp_enabled", "1")
    for worker in (main.personal_folders, main.recycle_purge, main.tunnel):
        monkeypatch.setattr(worker, "start_worker", lambda: None)
        monkeypatch.setattr(worker, "stop_worker", lambda: None)
    main.mcp_connector.hits.clear()
    with TestClient(main.app, base_url=ORIGIN, follow_redirects=False) as c:
        yield c


def register(client, uri=CALLBACK, **extra):
    return client.post("/register", json={
        "client_name": "Claude", "redirect_uris": [uri], "token_endpoint_auth_method": "none",
        "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"], **extra})


def start(client, client_id, **overrides):
    params = {"response_type": "code", "client_id": client_id, "redirect_uri": CALLBACK, "state": "st&ate",
              "code_challenge": CHALLENGE, "code_challenge_method": "S256", "resource": MCP, **overrides}
    return client.get("/authorize", params={k: v for k, v in params.items() if v is not None})


def answer(client, request_id, access="change", allow="1", origin=ORIGIN):
    return client.post("/api/mcp/authorize", data={"request": request_id, "access": access, "allow": allow},
                       headers={"Origin": origin} if origin else {})


def query(response):
    return {k: v[0] for k, v in parse_qs(urlparse(response.headers["location"]).query).items()}


def get_code(client, client_id, access="change"):
    request_id = query(start(client, client_id))["request"]
    done = answer(client, request_id, access)
    assert done.status_code == 303, done.text
    assert done.headers["location"].startswith(CALLBACK + "?")
    assert query(done)["state"] == "st&ate"
    return query(done)["code"]


def redeem(client, client_id, code, **overrides):
    return client.post("/token", data={"grant_type": "authorization_code", "client_id": client_id, "code": code,
                                       "redirect_uri": CALLBACK, "code_verifier": VERIFIER, "resource": MCP, **overrides})


def connect(client, access="change"):
    client_id = register(client).json()["client_id"]
    done = redeem(client, client_id, get_code(client, client_id, access))
    assert done.status_code == 200, done.text
    return client_id, done.json()


def refresh(client, client_id, token):
    return client.post("/token", data={"grant_type": "refresh_token", "client_id": client_id, "refresh_token": token})


def rpc(client, token, method="tools/list", params=None):
    headers = {"Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2025-06-18"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}, headers=headers)


def call(client, token, name, **arguments):
    return rpc(client, token, "tools/call", {"name": name, "arguments": arguments}).json()["result"]


def test_discovery_points_claude_at_the_sign_in(client):
    denied = rpc(client, None)
    assert denied.status_code == 401
    where = ORIGIN + "/.well-known/oauth-protected-resource/mcp"
    assert f'resource_metadata="{where}"' in denied.headers["www-authenticate"]
    resource = client.get(where).json()
    assert resource["resource"] == MCP
    assert resource["authorization_servers"] == [ORIGIN]
    meta = client.get("/.well-known/oauth-authorization-server").json()
    assert meta["issuer"] == ORIGIN
    assert meta["code_challenge_methods_supported"] == ["S256"]
    assert meta["registration_endpoint"] == ORIGIN + "/register"
    assert client.get("/.well-known/openid-configuration").status_code == 404


def test_full_flow_reads_and_writes(client):
    _, tokens = connect(client)
    listed = rpc(client, tokens["access_token"])
    assert listed.status_code == 200, listed.text
    assert "no-store" in listed.headers["cache-control"]
    names = {t["name"]: t["annotations"] for t in listed.json()["result"]["tools"]}
    assert set(names) == {"list_drives", "list_folder", "search_files", "read_file",
                          "write_text_file", "create_folder", "rename_item", "get_download_link", "get_upload_link", "move_item"}
    assert names["read_file"]["readOnlyHint"] is True and names["write_text_file"]["destructiveHint"] is True
    read = call(client, tokens["access_token"], "read_file", share="Documents", path="notes.txt")
    assert "hello" in [c["text"] for c in read["content"]]
    assert not call(client, tokens["access_token"], "create_folder", share="Documents", path="New").get("isError")


def test_read_only_choice_sticks_through_a_refresh(client):
    client_id, tokens = connect(client, access="read")
    assert tokens["scope"] == mcp_auth.READ
    tokens = refresh(client, client_id, tokens["refresh_token"]).json()
    assert tokens["scope"] == mcp_auth.READ
    assert call(client, tokens["access_token"], "create_folder", share="Documents", path="New")["isError"] is True


@pytest.mark.parametrize("uri", [
    "https://evil.example/callback", "https://claude.ai.evil.example/api/mcp/auth_callback",
    "https://claude.ai/other", "http://192.168.1.9:4000/callback", "http://localhost:4000/other",
    "http://localhost@evil.example:80/callback", CALLBACK + "?x=1",
])
def test_only_claude_can_register(client, uri):
    assert register(client, uri).status_code == 400


@pytest.mark.parametrize("uri", ["http://localhost:3118/callback", "http://127.0.0.1:50000/callback"])
def test_claude_code_can_register(client, uri):
    assert register(client, uri).status_code == 201


def test_wrong_verifier_burns_the_code(client):
    client_id = register(client).json()["client_id"]
    code = get_code(client, client_id)
    assert redeem(client, client_id, code, code_verifier="w" * 50).json()["error"] == "invalid_grant"
    assert redeem(client, client_id, code).json()["error"] == "invalid_grant"


def test_code_works_once_and_expires(client, world):
    client_id = register(client).json()["client_id"]
    code = get_code(client, client_id)
    assert redeem(client, client_id, code).status_code == 200
    assert redeem(client, client_id, code).status_code == 400
    late = get_code(client, client_id)
    world["skew"] = 61
    assert redeem(client, client_id, late).status_code == 400


def test_code_is_bound_to_its_client(client):
    first, second = (register(client).json()["client_id"] for _ in range(2))
    assert redeem(client, second, get_code(client, first)).status_code == 400


def test_other_redirect_and_resource_are_refused(client):
    client_id = register(client).json()["client_id"]
    assert start(client, client_id, redirect_uri="https://evil.example/").status_code == 400
    assert query(start(client, client_id, resource="https://other.example/mcp"))["error"] == "invalid_target"
    assert "error" in query(start(client, client_id, code_challenge=None))


def test_approval_needs_this_site_and_a_session(client, world):
    client_id = register(client).json()["client_id"]
    request_id = query(start(client, client_id))["request"]
    assert answer(client, request_id, origin="https://evil.example").status_code == 403
    assert answer(client, request_id, origin=None).status_code == 403
    user, world["user"] = world["user"], None
    assert answer(client, request_id).status_code == 401
    world["user"] = user
    assert answer(client, request_id).status_code == 303
    assert answer(client, request_id).status_code == 400  # one answer per request


def test_an_app_token_cannot_approve(client, world):
    world["user"] = None
    request_id = query(start(client, register(client).json()["client_id"]))["request"]
    res = client.post("/api/mcp/authorize", data={"request": request_id, "allow": "1"},
                      headers={"Origin": ORIGIN, "Authorization": "Bearer ugd_x"})
    assert res.status_code == 401


def test_deny_and_expired_request(client, world):
    client_id = register(client).json()["client_id"]
    denied = answer(client, query(start(client, client_id))["request"], allow="0")
    assert query(denied) == {"error": "access_denied", "state": "st&ate"}
    request_id = query(start(client, client_id))["request"]
    world["skew"] = 601
    assert client.get("/api/mcp/request", params={"request": request_id}).status_code == 404
    assert answer(client, request_id).status_code == 400


def test_consent_page_shows_where_access_goes(client):
    request_id = query(start(client, register(client).json()["client_id"]))["request"]
    page = client.get("/mcp/authorize", params={"request": request_id})
    assert page.status_code == 200 and "https://claude.ai" in page.headers["content-security-policy"]
    assert client.get("/api/mcp/request", params={"request": request_id}).json() == {"host": "claude.ai", "can_change": True}


def test_refresh_rotates_and_a_late_replay_ends_the_connection(client, world):
    client_id, old = connect(client)
    new = refresh(client, client_id, old["refresh_token"]).json()
    # Two chats refreshing at once: the second is refused, the connection lives.
    assert refresh(client, client_id, old["refresh_token"]).json()["error"] == "invalid_grant"
    assert rpc(client, new["access_token"]).status_code == 200
    world["skew"] = 61
    assert refresh(client, client_id, old["refresh_token"]).status_code == 400
    assert rpc(client, new["access_token"]).status_code == 401
    assert refresh(client, client_id, new["refresh_token"]).status_code == 400


def test_access_token_lasts_an_hour(client, world):
    client_id, tokens = connect(client)
    world["skew"] = 3601
    assert rpc(client, tokens["access_token"]).status_code == 401
    assert refresh(client, client_id, tokens["refresh_token"]).status_code == 200


def test_idle_connection_ends(client, world):
    client_id, tokens = connect(client)
    world["skew"] = mcp_auth.IDLE_TTL_S + 1
    assert refresh(client, client_id, tokens["refresh_token"]).json()["error"] == "invalid_grant"


def test_connection_ends_at_ninety_days_even_if_used(client, world):
    client_id, tokens = connect(client)
    for day in range(20, 90, 20):
        world["skew"] = day * 86400
        tokens = refresh(client, client_id, tokens["refresh_token"]).json()
    world["skew"] = mcp_auth.MAX_AGE_S + 1
    assert refresh(client, client_id, tokens["refresh_token"]).status_code == 400


def test_removed_or_recreated_nas_user_loses_access(client, world):
    client_id, tokens = connect(client)
    world["accounts"]["alex"] = 1002
    assert rpc(client, tokens["access_token"]).status_code == 401
    del world["accounts"]["alex"]
    assert rpc(client, tokens["access_token"]).status_code == 401
    assert refresh(client, client_id, tokens["refresh_token"]).status_code == 400


def test_live_host_accounts_win_over_the_stale_container_copy(client, world, monkeypatch, tmp_path):
    host = tmp_path / "passwd"
    host.write_text("alex:x:1001:100::/home/alex:/bin/sh\nsam:x:1002:100::/home/sam:/bin/sh\n")
    monkeypatch.setattr("users._HOST_PASSWD", host)
    _, tokens = connect(client)
    assert rpc(client, tokens["access_token"]).status_code == 200
    host.write_text("sam:x:1002:100::/home/sam:/bin/sh\n")  # getpwnam still finds alex
    assert rpc(client, tokens["access_token"]).status_code == 401


def test_old_session_cannot_approve_for_a_recreated_account(client, world):
    request_id = query(start(client, register(client).json()["client_id"]))["request"]
    world["accounts"]["alex"] = 1002  # the session still says 1001
    assert answer(client, request_id).status_code == 400


def test_code_does_not_follow_a_new_public_address(client, monkeypatch):
    client_id = register(client).json()["client_id"]
    request_id = query(start(client, client_id, resource=None))["request"]
    code = query(answer(client, request_id))["code"]
    monkeypatch.setattr(main.settings, "public_base_url", "https://new.example.com")
    assert redeem(client, client_id, code, resource="https://new.example.com/mcp").json()["error"] == "invalid_grant"


def test_unlinked_email_loses_access(client, world, monkeypatch):
    from types import SimpleNamespace
    linked = {"me@example.com": SimpleNamespace(username="alex", uid=1001)}
    monkeypatch.setattr(mcp_auth, "resolve_nas_user", linked.get)
    world["user"] = {**world["user"], "email": "me@example.com", "via": "google"}
    _, tokens = connect(client)
    assert rpc(client, tokens["access_token"]).status_code == 200
    linked.clear()
    assert rpc(client, tokens["access_token"]).status_code == 401


def test_tokens_only_work_on_their_own_routes(client):
    _, tokens = connect(client)
    verifier = "a" * 43
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    app_token = cli_tokens.redeem_code(cli_tokens.issue_code("alex", "", "Mac", challenge), verifier)["token"]
    for token in (app_token, tokens["refresh_token"], "nonsense"):
        assert rpc(client, token).status_code == 401
    for token in (tokens["access_token"], tokens["refresh_token"]):
        assert client.get("/api/files", headers={"Authorization": f"Bearer {token}"}).status_code == 401
    assert client.get("/api/files", headers={"Authorization": f"Bearer {app_token}"}).status_code == 200


def test_listed_with_app_sign_ins_and_revoked_there(client, world):
    _, tokens = connect(client, access="read")
    session = client.get("/api/cli/sessions").json()["sessions"][0]
    assert session["device"] == "Claude (read only)"
    owner, world["user"] = world["user"], {**world["user"], "username": "sam"}
    assert client.get("/api/cli/sessions").json()["sessions"] == []
    assert client.delete(f"/api/cli/sessions/{session['id']}").status_code == 404
    world["user"] = owner
    assert client.delete(f"/api/cli/sessions/{session['id']}").status_code == 200
    assert rpc(client, tokens["access_token"]).status_code == 401
    assert client.get("/api/cli/sessions").json()["sessions"] == []


def test_claude_can_disconnect_itself(client):
    client_id, tokens = connect(client)
    assert client.post("/revoke", data={"token": tokens["access_token"], "client_id": client_id}).status_code == 200
    assert rpc(client, tokens["access_token"]).status_code == 401


def test_off_is_404_and_stops_live_tokens(client, monkeypatch):
    _, tokens = connect(client)
    monkeypatch.setattr(main.settings, "mcp_enabled", "")
    assert rpc(client, tokens["access_token"]).status_code == 404
    for path in ("/authorize", "/.well-known/oauth-authorization-server", "/mcp/authorize", "/api/mcp/request?request=x"):
        assert client.get(path).status_code == 404
    assert register(client).status_code == 404
    monkeypatch.setattr(main.settings, "mcp_enabled", "1")
    assert rpc(client, tokens["access_token"]).status_code == 200


def test_plain_http_address_keeps_it_off(client, monkeypatch):
    monkeypatch.setattr(main.settings, "public_base_url", "http://192.168.1.50:8790")
    assert register(client).status_code == 404


def test_new_public_address_needs_a_new_connection(client, monkeypatch):
    _, tokens = connect(client)
    monkeypatch.setattr(main.settings, "public_base_url", "https://new.example.com")
    assert rpc(client, tokens["access_token"]).status_code == 401
    assert client.get("/.well-known/oauth-authorization-server").json()["issuer"] == "https://new.example.com"


def test_registration_is_rate_limited(client):
    assert [register(client).status_code for _ in range(21)] == [201] * 20 + [429]


def test_failed_token_calls_are_rate_limited_but_good_ones_are_not(client):
    client_id, tokens = connect(client)
    for _ in range(35):
        res = refresh(client, client_id, tokens["refresh_token"])
        assert res.status_code == 200
        tokens = res.json()
    codes = [redeem(client, client_id, "bad").status_code for _ in range(31)]
    assert codes == [400] * 30 + [429]


def test_nothing_secret_is_stored(client, world):
    _, tokens = connect(client)
    raw = Path(main.get_settings().mcp_db_path).read_bytes()
    assert tokens["access_token"].encode() not in raw and tokens["refresh_token"].encode() not in raw


def test_setting_is_off_by_default_and_checked(monkeypatch):
    view = runtime_settings.admin_view(main.settings)
    assert view["values"]["mcp_enabled"] == "" and view["effective"]["mcp_available"] is True
    with pytest.raises(runtime_settings.SettingsError):
        runtime_settings._clean_values({"mcp_enabled": "yes"})


def test_settings_can_turn_off_an_env_default(monkeypatch, tmp_path):
    import mcp_server
    from config import Settings
    s = Settings(config_dir=str(tmp_path), public_base_url=ORIGIN, mcp_enabled="1", session_secret="s" * 40)
    monkeypatch.setattr(runtime_settings, "_env_defaults", {})
    runtime_settings.apply(s)
    assert mcp_server.enabled(s)
    runtime_settings.update({"mcp_enabled": "0"}, None, s)
    assert not mcp_server.enabled(s)
    runtime_settings.update({"mcp_enabled": "1"}, None, s)
    assert mcp_server.enabled(s)


# --- Whole files ---------------------------------------------------------------


def link(client, token, name, **arguments):
    result = call(client, token, name, share="Documents", **arguments)
    assert not result.get("isError"), result
    return json.loads(result["content"][0]["text"])


def failed(result):
    assert result["isError"], result
    return result["content"][0]["text"]


def test_download_link_serves_the_exact_file(client, tmp_path):
    data = bytes(range(256)) * 1000
    (tmp_path / "share" / "a.zip").write_bytes(data)
    _, tokens = connect(client, "read")
    got = link(client, tokens["access_token"], "get_download_link", path="a.zip")
    assert got["size"] == len(data) and got["url"].startswith(ORIGIN + "/api/mcp/files/")
    for _ in range(2):  # a retry or a link preview doesn't use it up
        res = client.get(got["url"])
        assert res.status_code == 200 and res.content == data
    assert res.headers["content-disposition"].startswith("attachment")
    assert client.put(got["url"], content=b"x").status_code == 404
    assert (tmp_path / "share" / "a.zip").read_bytes() == data


def test_upload_link_saves_once(client, tmp_path):
    _, tokens = connect(client)
    got = link(client, tokens["access_token"], "get_upload_link", path="new.bin")
    assert got["folder_url"] == ORIGIN + "/open?share=Documents&path="
    assert client.get(got["url"]).status_code == 404
    data = b"\0\xff" * 200_000
    res = client.put(got["url"], content=data)
    assert res.status_code == 201, res.text
    assert res.json()["path"] == "new.bin"
    assert (tmp_path / "share" / "new.bin").read_bytes() == data
    assert client.put(got["url"], content=b"again").status_code == 404
    assert (tmp_path / "share" / "new.bin").read_bytes() == data


def test_upload_needs_overwrite_to_replace(client, tmp_path):
    notes = tmp_path / "share" / "notes.txt"
    _, tokens = connect(client)
    token = tokens["access_token"]
    assert "already exists" in failed(call(client, token, "get_upload_link", share="Documents", path="notes.txt"))
    late = link(client, token, "get_upload_link", path="late.txt")["url"]
    (tmp_path / "share" / "late.txt").write_text("mine")  # appeared after the link was made
    assert client.put(late, content=b"x").status_code == 409
    assert (tmp_path / "share" / "late.txt").read_text() == "mine"
    url = link(client, token, "get_upload_link", path="notes.txt", overwrite=True)["url"]
    assert client.put(url, content=b"new").status_code == 201
    assert notes.read_text() == "new"


def test_read_only_connection_gets_no_upload_link(client):
    _, tokens = connect(client, "read")
    assert "read only" in failed(call(client, tokens["access_token"], "get_upload_link", share="Documents", path="x.bin"))


@pytest.mark.parametrize("path", ["#recycle/x.bin", "../x.bin", ""])
def test_upload_link_refuses_bad_places(client, tmp_path, path):
    (tmp_path / "share" / "#recycle").mkdir()
    _, tokens = connect(client)
    failed(call(client, tokens["access_token"], "get_upload_link", share="Documents", path=path))


@pytest.mark.parametrize("end", ["expire", "disconnect", "delete account", "turn off"])
def test_links_end_with_the_connection(client, world, monkeypatch, tmp_path, end):
    client_id, tokens = connect(client)
    down = link(client, tokens["access_token"], "get_download_link", path="notes.txt")["url"]
    up = link(client, tokens["access_token"], "get_upload_link", path="new.txt")["url"]
    if end == "expire":
        world["skew"] = 601
    elif end == "disconnect":
        client.post("/revoke", data={"client_id": client_id, "token": tokens["refresh_token"]})
    elif end == "delete account":
        world["accounts"]["alex"] = 1002
    else:
        monkeypatch.setattr(main.settings, "mcp_enabled", "0")
    assert client.get(down).status_code == 404
    assert client.put(up, content=b"x").status_code == 404
    assert not (tmp_path / "share" / "new.txt").exists()


def test_upload_rechecks_write_access_and_size(client, monkeypatch, tmp_path):
    _, tokens = connect(client)
    first, second = (link(client, tokens["access_token"], "get_upload_link", path="new.txt")["url"] for _ in range(2))
    monkeypatch.setattr(mcp_files, "UPLOAD_MAX_BYTES", 4)
    assert client.put(first, content=b"12345").status_code == 413
    assert client.put(first, content=iter([b"123", b"45"])).status_code == 413  # no length given
    monkeypatch.setattr(mcp_tools, "list_shares_for_user", lambda *a: [{"id": "Documents", "can_read": True, "can_write": False}])
    assert client.put(second, content=b"1").status_code == 403
    assert sorted(p.name for p in (tmp_path / "share").iterdir()) == ["notes.txt"]


def test_access_that_ends_during_an_upload_leaves_no_file(client, tmp_path):
    client_id, tokens = connect(client)
    url = link(client, tokens["access_token"], "get_upload_link", path="new.txt")["url"]

    def body():
        yield b"first"
        with mcp_auth._database() as conn:
            conn.execute("UPDATE connections SET revoked_at = 1")
        yield b"second"

    assert client.put(url, content=body()).status_code == 403
    assert [p.name for p in (tmp_path / "share").iterdir()] == ["notes.txt"]


def test_link_does_not_follow_a_swapped_symlink(client, tmp_path):
    share = tmp_path / "share"
    (share / "other.txt").write_text("other")
    _, tokens = connect(client)
    down = link(client, tokens["access_token"], "get_download_link", path="notes.txt")["url"]
    up = link(client, tokens["access_token"], "get_upload_link", path="notes.txt", overwrite=True)["url"]
    (share / "notes.txt").unlink()
    (share / "notes.txt").symlink_to(share / "other.txt")
    assert client.get(down).status_code == 409
    assert client.put(up, content=b"x").status_code == 409
    assert (share / "other.txt").read_text() == "other"


def test_links_do_not_follow_a_new_public_address(client, monkeypatch):
    _, tokens = connect(client)
    url = link(client, tokens["access_token"], "get_download_link", path="notes.txt")["url"]
    monkeypatch.setattr(main.settings, "public_base_url", "https://new.example.com")
    assert client.get(url).status_code == 404


def test_upload_lands_on_the_exact_name_the_link_was_made_for(client, tmp_path):
    share = tmp_path / "share"
    (share / "sub").mkdir()
    (share / "sub" / " report.txt").write_text("spaced")
    (share / "sub" / "report.txt").write_text("unrelated")
    (share / "alias").symlink_to(share / "sub" / " report.txt")
    _, tokens = connect(client)
    url = link(client, tokens["access_token"], "get_upload_link", path="alias", overwrite=True)["url"]
    assert client.put(url, content=b"new").status_code == 201
    assert (share / "sub" / "report.txt").read_text() == "unrelated"
    assert (share / "sub" / " report.txt").read_text() == "new"
