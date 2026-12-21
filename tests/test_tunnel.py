"""The cloudflared supervisor, driven with a fake cloudflared script."""

import stat
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))

import tunnel  # noqa: E402

FAKE = """#!/bin/sh
echo "args: $*" >&2
echo "token-length: ${#TUNNEL_TOKEN}" >&2
echo "2026-11-29T00:00:00Z INF Registered tunnel connection connIndex=0" >&2
exec sleep 30
"""

FAILING = """#!/bin/sh
echo "2026-11-29T00:00:00Z ERR Provided Tunnel token is not valid." >&2
exit 1
"""


def _script(tmp_path: Path, body: str) -> str:
    path = tmp_path / "cloudflared"
    path.write_text(body)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return str(path)


def _wait(predicate, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.05)
    return False


@pytest.fixture
def token():
    return {"value": ""}


def test_no_token_starts_nothing(tmp_path, token):
    sup = tunnel.TunnelSupervisor(lambda: token["value"], binary=lambda: _script(tmp_path, FAKE))
    sup.tick()
    assert sup.status() == {"configured": False, "installed": True, "running": False,
                            "connected": False, "error": "", "restarts": 0}


def test_token_starts_cloudflared_with_token_in_env_not_argv(tmp_path, token):
    sup = tunnel.TunnelSupervisor(lambda: token["value"], binary=lambda: _script(tmp_path, FAKE))
    token["value"] = "t" * 60
    try:
        sup.tick()
        assert _wait(lambda: sup.status()["connected"])
        lines = list(sup._state.lines)
        assert f"args: tunnel --no-autoupdate --protocol {tunnel.DEFAULT_PROTOCOL} --ha-connections {tunnel.DEFAULT_HA_CONNECTIONS} run" in lines
        assert "token-length: 60" in lines
        assert not any("t" * 60 in line for line in lines)
    finally:
        sup.stop()
    assert sup.status()["running"] is False


def test_transport_settings_come_from_env(monkeypatch):
    monkeypatch.setenv("TUNNEL_PROTOCOL", "quic")
    monkeypatch.setenv("TUNNEL_HA_CONNECTIONS", "4")
    assert tunnel.transport_args() == ["--protocol", "quic", "--ha-connections", "4"]


@pytest.mark.parametrize("proto,ha", [("carrier-pigeon", "4"), ("http2", "zero"), ("http2", "0"), ("http2", "99")])
def test_bad_transport_settings_fall_back_to_defaults(monkeypatch, proto, ha):
    monkeypatch.setenv("TUNNEL_PROTOCOL", proto)
    monkeypatch.setenv("TUNNEL_HA_CONNECTIONS", ha)
    args = tunnel.transport_args()
    assert args[1] in ("http2", "quic", "auto")
    assert 1 <= int(args[3]) <= tunnel.MAX_HA_CONNECTIONS
    if proto == "carrier-pigeon":
        assert args[1] == tunnel.DEFAULT_PROTOCOL
    else:
        assert args[3] == str(tunnel.DEFAULT_HA_CONNECTIONS)


def test_changed_token_restarts_and_cleared_token_stops(tmp_path, token):
    sup = tunnel.TunnelSupervisor(lambda: token["value"], binary=lambda: _script(tmp_path, FAKE))
    token["value"] = "a" * 50
    try:
        sup.tick()
        first = sup._state.proc
        assert first is not None
        token["value"] = "b" * 50
        sup.tick()
        second = sup._state.proc
        assert second is not None and second is not first
        assert first.poll() is not None
        token["value"] = ""
        sup.tick()
        assert sup._state.proc is None
        assert second.poll() is not None
    finally:
        sup.stop()


def test_crash_is_reported_and_restarted_after_backoff(tmp_path, token):
    now = {"t": 1000.0}
    sup = tunnel.TunnelSupervisor(lambda: token["value"], binary=lambda: _script(tmp_path, FAILING),
                                  clock=lambda: now["t"])
    token["value"] = "c" * 50
    sup.tick()
    proc = sup._state.proc
    assert proc is not None
    proc.wait(timeout=5)
    assert _wait(lambda: "not valid" in sup.status()["error"])
    sup.tick()  # notices the exit, schedules a restart
    status = sup.status()
    assert status["running"] is False
    assert status["restarts"] == 1
    assert "Tunnel token is not valid" in status["error"]
    sup.tick()  # still inside the backoff window
    assert sup._state.proc is None
    now["t"] += tunnel.MIN_BACKOFF_S + 1
    sup.tick()
    assert sup._state.proc is not None
    sup.stop()


def test_missing_binary_is_reported(token):
    sup = tunnel.TunnelSupervisor(lambda: token["value"], binary=lambda: None)
    token["value"] = "d" * 50
    sup.tick()
    status = sup.status()
    assert status["installed"] is False
    assert status["running"] is False
    assert "isn't installed" in status["error"]


def test_short_error_keeps_the_message():
    line = "2026-11-29T00:00:00Z ERR failed to connect to the edge error=\"timeout\""
    assert tunnel._short_error(line) == 'failed to connect to the edge error="timeout"'

