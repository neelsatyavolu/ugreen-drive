"""Runs the Cloudflare Tunnel for the drive when an admin has saved a tunnel token.

Remote access used to need a second container in the compose file. Now the
token is pasted in setup (or Settings → Remote access) and this module keeps
one `cloudflared` process running with it, inside the drive's own container.
Host networking means the tunnel's public hostname points at
http://localhost:<WEB_PORT>.

Only the main app process runs the supervisor (see `main.lifespan`). It
checks the saved token every few seconds: a new token restarts cloudflared,
a cleared one stops it, and a crash restarts it after a short delay that grows (1 s up to 60 s)
and resets once the tunnel has stayed up for a few minutes.
The token travels in the TUNNEL_TOKEN environment variable, never argv.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Callable

log = logging.getLogger("ugreen_drive.tunnel")

POLL_S = 3.0
# Every second offline is the public site down, so retry fast at first.
BACKOFF_STEPS_S = (1.0, 2.0, 5.0, 10.0, 30.0, 60.0)
MAX_BACKOFF_S = BACKOFF_STEPS_S[-1]
# A tunnel that stayed registered this long counts as healthy: its next crash
# starts over at the first step instead of where the last outage left off.
HEALTHY_RESET_S = 180.0
CONNECTED_MARK = "Registered tunnel connection"
# Cloudflare gives no specific reason when it refuses a connector. The usual
# cause is too many connectors registered for the tunnel, e.g. another
# cloudflared (a second container, a test) running with the same token.
REFUSED_MARK = "error registering the connection"
REFUSED_HINT = (
    "Cloudflare refused this tunnel connection. This usually means too many connectors are "
    "registered for the tunnel: check for another cloudflared running with the same token."
)
LOG_LINES = 30

# Transport between cloudflared and Cloudflare's edge. On a DXP2800 behind
# home fiber, HTTP/2 with 8 connections moved large files 1.3-2.5x faster than
# cloudflared's default (QUIC, 4 connections), measured from two networks.
# TUNNEL_PROTOCOL=quic (or auto) and TUNNEL_HA_CONNECTIONS change them.
DEFAULT_PROTOCOL = "http2"
PROTOCOLS = ("http2", "quic", "auto")
# Connections from this connector to the edge (cloudflared's default is 4).
DEFAULT_HA_CONNECTIONS = 8
MAX_HA_CONNECTIONS = 16


def transport_args() -> list[str]:
    """cloudflared flags for protocol and connection count, from env with safe defaults."""
    proto = os.environ.get("TUNNEL_PROTOCOL", "").strip().lower() or DEFAULT_PROTOCOL
    if proto not in PROTOCOLS:
        log.warning("Ignoring TUNNEL_PROTOCOL=%r (use one of %s)", proto, ", ".join(PROTOCOLS))
        proto = DEFAULT_PROTOCOL
    raw = os.environ.get("TUNNEL_HA_CONNECTIONS", "").strip()
    ha = DEFAULT_HA_CONNECTIONS
    if raw:
        try:
            ha = int(raw)
        except ValueError:
            ha = 0
        if not 1 <= ha <= MAX_HA_CONNECTIONS:
            log.warning("Ignoring TUNNEL_HA_CONNECTIONS=%r (use 1-%d)", raw, MAX_HA_CONNECTIONS)
            ha = DEFAULT_HA_CONNECTIONS
    return ["--protocol", proto, "--ha-connections", str(ha)]


def find_binary() -> str | None:
    return os.environ.get("CLOUDFLARED_BIN") or shutil.which("cloudflared")


@dataclass
class _State:
    token: str = ""
    proc: subprocess.Popen[str] | None = None
    connected: bool = False
    started_at: float = 0.0
    restarts: int = 0
    failures: int = 0  # crashes since the tunnel was last healthy
    connected_at: float = 0.0
    refused: bool = False
    next_start: float = 0.0
    error: str = ""
    lines: deque[str] = field(default_factory=lambda: deque(maxlen=LOG_LINES))


class TunnelSupervisor:
    """Keeps at most one cloudflared process in line with the saved token."""

    def __init__(
        self,
        token_source: Callable[[], str],
        binary: Callable[[], str | None] = find_binary,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._token_source = token_source
        self._binary = binary
        self._clock = clock
        self._lock = threading.Lock()
        self._state = _State()

    # One pass of the loop; tests call this directly.
    def tick(self) -> None:
        token = (self._token_source() or "").strip()
        with self._lock:
            st = self._state
            if token != st.token:
                self._stop_locked()
                st.token = token
                st.error = ""
                st.failures = 0
                st.next_start = 0.0
                st.restarts = 0
            if not token:
                return
            if st.proc is not None and st.proc.poll() is None:
                return
            if st.proc is not None:
                code = st.proc.returncode
                if st.connected and self._clock() - st.connected_at >= HEALTHY_RESET_S:
                    st.failures = 0
                st.proc = None
                st.connected = False
                st.error = st.error or f"cloudflared stopped (exit code {code})"
                delay = self._schedule_restart_locked()
                st.restarts += 1
                if st.refused:
                    log.warning("%s Retrying in %.0fs.", REFUSED_HINT, delay)
                else:
                    log.warning("Tunnel stopped (exit %s); restarting in %.0fs", code, delay)
            if self._clock() < st.next_start:
                return
            self._start_locked(token)

    def _schedule_restart_locked(self) -> float:
        st = self._state
        delay = BACKOFF_STEPS_S[min(st.failures, len(BACKOFF_STEPS_S) - 1)]
        st.failures += 1
        st.next_start = self._clock() + delay
        return delay

    def _start_locked(self, token: str) -> None:
        st = self._state
        binary = self._binary()
        if not binary:
            st.error = "cloudflared isn't installed in this image"
            st.next_start = self._clock() + MAX_BACKOFF_S
            return
        env = {**os.environ, "TUNNEL_TOKEN": token}
        try:
            # as_root: as_user() switches the whole process's euid while a file
            # operation runs, so without the lock cloudflared could be forked as
            # whichever NAS user's request was in flight.
            with _as_root():
                proc = subprocess.Popen(
                    [binary, "tunnel", "--no-autoupdate", *transport_args(), "run"],
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                    text=True,
                    bufsize=1,
                )
        except OSError as e:
            st.error = f"Could not start cloudflared: {e}"
            self._schedule_restart_locked()
            return
        st.proc = proc
        st.connected = False
        st.error = ""
        st.refused = False
        st.started_at = self._clock()
        threading.Thread(target=self._read_log, args=(proc,), name="tunnel-log", daemon=True).start()
        log.info("Tunnel started (pid %s)", proc.pid)

    def _read_log(self, proc: subprocess.Popen[str]) -> None:
        assert proc.stderr is not None
        for raw in proc.stderr:
            line = raw.rstrip()
            if not line:
                continue
            with self._lock:
                st = self._state
                if st.proc is not proc:
                    continue
                st.lines.append(line)
                if CONNECTED_MARK in line:
                    if not st.connected:
                        st.connected_at = self._clock()
                    st.connected = True
                    st.error = ""
                elif REFUSED_MARK in line:
                    st.refused = True
                    st.error = REFUSED_HINT
                elif st.refused:
                    continue  # keep the hint over the shutdown lines that follow
                elif " ERR " in line or "error=" in line:
                    st.error = _short_error(line)

    def _stop_locked(self) -> None:
        """Stop cloudflared. The handle is only dropped once the process has exited,
        so a failed signal is retried on the next pass instead of orphaning it."""
        st = self._state
        proc = st.proc
        st.connected = False
        if proc is None:
            return
        if proc.poll() is None:
            with _as_root():  # signal a root-owned child with root's euid
                proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                with _as_root():
                    proc.kill()
                proc.wait(timeout=5)
            log.info("Tunnel stopped")
        st.proc = None

    def stop(self) -> None:
        with self._lock:
            self._stop_locked()

    def status(self) -> dict[str, object]:
        with self._lock:
            st = self._state
            running = st.proc is not None and st.proc.poll() is None
            return {
                "configured": bool(st.token),
                "installed": bool(self._binary()),
                "running": running,
                "connected": running and st.connected,
                "error": st.error,
                "restarts": st.restarts,
            }


def _as_root():
    import fsops  # local import: fsops pulls in settings

    return fsops.as_root()


def _short_error(line: str) -> str:
    """The readable part of a cloudflared log line (after the level)."""
    for mark in (" ERR ", " WRN "):
        if mark in line:
            return line.split(mark, 1)[1].strip()[:300]
    return line.strip()[:300]


# Process-wide supervisor ---------------------------------------------------------

_supervisor: TunnelSupervisor | None = None
_stop = threading.Event()
_worker: threading.Thread | None = None


def _saved_token() -> str:
    from config import get_settings

    return get_settings().tunnel_token


def supervisor() -> TunnelSupervisor:
    global _supervisor
    if _supervisor is None:
        _supervisor = TunnelSupervisor(_saved_token)
    return _supervisor


def start_worker() -> None:
    global _worker
    sup = supervisor()
    _stop.clear()

    def run() -> None:
        while not _stop.is_set():
            try:
                sup.tick()
            except Exception:
                log.exception("Tunnel supervisor pass failed")
            _stop.wait(POLL_S)

    _worker = threading.Thread(target=run, name="tunnel", daemon=True)
    _worker.start()


def stop_worker() -> None:
    _stop.set()
    if _worker:
        _worker.join(timeout=10)
    supervisor().stop()


def status() -> dict[str, object]:
    return supervisor().status()
