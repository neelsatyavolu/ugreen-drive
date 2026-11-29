"""First-run setup: the tunnel token setting, setup status and the public-address check."""
import asyncio
import json
import sys
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
import main  # noqa: E402
import runtime_settings  # noqa: E402
from config import Settings  # noqa: E402

TOKEN = "eyJhIjoiMTIzIiwidCI6IjQ1NiIsInMiOiJmaWN0aW9uYWwtdGVzdC10b2tlbiJ9"


@pytest.fixture
def s(tmp_path, monkeypatch):
    settings = Settings(config_dir=str(tmp_path), session_secret="y" * 40,
                        public_base_url="", lan_origin="http://192.168.1.50:8790")
    runtime_settings._env_defaults.clear()
    runtime_settings.apply(settings)
    monkeypatch.setattr(main, "settings", settings)
    yield settings
    runtime_settings._env_defaults.clear()


@pytest.fixture
def admin(s, monkeypatch):
    user = {"username": "admin", "uid": 1001, "gid": 100}
    monkeypatch.setattr(main, "_require_session_user", lambda request: user)
    monkeypatch.setattr(main, "_require_user", lambda request: user)
    monkeypatch.setattr(main, "is_nas_admin", lambda name: name == "admin")
    monkeypatch.setattr(main, "list_shares_for_user", lambda *a: [])
    monkeypatch.setattr(main, "user_group_names", lambda *a: [])
    return TestClient(main.app, base_url="https://drive.example.com")


@pytest.mark.parametrize("pasted", [
    TOKEN,
    f"  {TOKEN}\n",
    f"sudo cloudflared service install {TOKEN}",
    f"cloudflared.exe service install '{TOKEN}'",
    f"docker run cloudflare/cloudflared:latest tunnel --no-autoupdate run --token {TOKEN}",
])
def test_tunnel_token_is_pulled_out_of_a_pasted_command(pasted):
    assert runtime_settings.clean_tunnel_token(pasted) == TOKEN


@pytest.mark.parametrize("bad", ["hello", "https://drive.example.com", "x" * 5000])
def test_tunnel_token_rejects_things_that_are_not_tokens(bad):
    with pytest.raises(runtime_settings.SettingsError):
        runtime_settings.clean_tunnel_token(bad)


def test_tunnel_token_is_secret_in_the_admin_view(s):
    runtime_settings.update({"tunnel_token": TOKEN}, None, s)
    assert s.tunnel_token == TOKEN
    view = runtime_settings.admin_view(s)
    assert view["values"]["tunnel_token"] == {"set": True}
    runtime_settings.update({"tunnel_token": ""}, None, s)  # blank keeps it
    assert s.tunnel_token == TOKEN
    runtime_settings.update({"clear": ["tunnel_token"]}, None, s)
    assert s.tunnel_token == ""


def test_setup_is_needed_until_an_admin_finishes_it(admin, s):
    assert admin.get("/api/me").json()["setup_needed"] is True
    status = admin.get("/api/admin/setup").json()
    assert status["setup_done"] is False
    assert status["tunnel"]["configured"] is False
    assert status["lan_origin"] == "http://192.168.1.50:8790"
    r = admin.put("/api/admin/settings", json={"values": {"setup_done": "1"}},
                  headers={"Origin": "https://drive.example.com"})
    assert r.status_code == 200, r.text
    assert admin.get("/api/me").json()["setup_needed"] is False


def test_setup_is_never_needed_for_non_admins(admin, monkeypatch):
    monkeypatch.setattr(main, "is_nas_admin", lambda name: False)
    assert admin.get("/api/me").json()["setup_needed"] is False
    assert admin.get("/api/admin/setup").status_code == 403


def test_health_names_this_drive(admin):
    body = admin.get("/api/health").json()
    assert body["status"] == "ok"
    assert len(body["drive"]) == 16
    assert body["drive"] == main._drive_instance_id()


def _check(admin):
    r = admin.post("/api/admin/setup/check", headers={"Origin": "https://drive.example.com"})
    assert r.status_code == 200, r.text
    return r.json()


def test_check_needs_an_https_public_address(admin, s):
    assert "public address first" in _check(admin)["detail"]
    runtime_settings.update({"public_base_url": "http://drive.example.com"}, None, s)
    assert "https://" in _check(admin)["detail"]


def _answer(code=200, body=b"", error=None):
    seen = []

    async def fetch(url, limit=4096):
        seen.append(url)
        if error:
            raise error
        return code, body

    fetch.seen = seen
    return fetch


def test_check_confirms_the_public_address_reaches_this_drive(admin, s, monkeypatch):
    runtime_settings.update({"public_base_url": "https://drive.example.com"}, None, s)
    fake = _answer(200, json.dumps({"status": "ok", "drive": main._drive_instance_id()}).encode())
    monkeypatch.setattr(main, "_fetch_small", fake)
    result = _check(admin)
    assert result["reachable"] is True
    assert fake.seen == ["https://drive.example.com/api/health"]


def test_check_spots_another_site_a_dead_tunnel_and_no_answer(admin, s, monkeypatch):
    runtime_settings.update({"public_base_url": "https://drive.example.com"}, None, s)
    monkeypatch.setattr(main, "_fetch_small", _answer(200, b'{"status": "ok", "drive": "someone-else"}'))
    assert "not as this drive" in _check(admin)["detail"]
    monkeypatch.setattr(main, "_fetch_small", _answer(200, b"[]"))
    assert "not as this drive" in _check(admin)["detail"]
    monkeypatch.setattr(main, "_fetch_small", _answer(530))
    assert "localhost:8790" in _check(admin)["detail"]
    monkeypatch.setattr(main, "_fetch_small", _answer(error=httpx.ConnectError("no route")))
    result = _check(admin)
    assert result["reachable"] is False
    assert "didn't answer" in result["detail"]


def test_fetch_small_keeps_only_the_first_bytes(monkeypatch):
    def handler(request):
        return httpx.Response(200, content=b"x" * 100_000)

    real = httpx.AsyncClient
    monkeypatch.setattr(main.httpx, "AsyncClient",
                        lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    code, raw = asyncio.run(main._fetch_small("https://drive.example.com/api/health", limit=4096))
    assert code == 200
    assert len(raw) == 4096
