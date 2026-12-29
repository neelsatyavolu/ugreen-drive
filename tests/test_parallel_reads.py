"""Reads must never wait for another request's file work (they used to queue on one lock)."""
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
import credentials  # noqa: E402
import fsops  # noqa: E402


@pytest.fixture
def per_thread_root(monkeypatch):
    """A root process on Linux whose identity switches are per thread."""
    creds = threading.local()
    calls = []

    def switch(uid, gid, groups):
        calls.append((uid, gid, sorted(groups)))
        creds.uid = uid

    monkeypatch.setattr(fsops.os, "getuid", lambda: 0)
    monkeypatch.setattr(fsops, "_HOST_GROUP", Path("/nonexistent/group"))
    monkeypatch.setattr(fsops, "_host_username_for_uid", lambda uid: None)
    monkeypatch.setattr(credentials, "PER_THREAD", True)
    monkeypatch.setattr(credentials, "switch_thread", switch)
    monkeypatch.setattr(credentials, "thread_groups", lambda name, uid, gid: [gid])
    return creds, calls


def _run_while_changing(fn):
    """Run fn in another thread while this one holds as_user for a change."""
    done = threading.Event()

    def run():
        fn()
        done.set()

    with fsops.as_user(1001, 100, "alex"):
        threading.Thread(target=run, daemon=True).start()
        return done.wait(2)


def test_a_listing_does_not_wait_for_a_change(per_thread_root, monkeypatch, tmp_path):
    (tmp_path / "a.txt").write_text("x")

    def listing():
        with fsops.use_share_root(tmp_path):
            assert [i["name"] for i in fsops.list_dir("", 1002, 100)["items"]] == ["a.txt"]

    assert _run_while_changing(listing)


def test_root_work_does_not_wait_for_a_change(per_thread_root):
    def root_work():
        with fsops.as_root():
            pass

    assert _run_while_changing(root_work)


def test_changes_still_take_turns(per_thread_root):
    def change():
        with fsops.as_user(1002, 100, "sam"):
            pass

    assert not _run_while_changing(change)


def test_identity_is_restored_after_an_error(per_thread_root):
    creds, calls = per_thread_root
    with pytest.raises(ValueError):
        with fsops.as_user(1002, 100, "sam", shared=True):
            assert creds.uid == 1002
            raise ValueError
    assert creds.uid == 0
    assert [c[0] for c in calls] == [1002, 0]


def test_without_per_thread_identities_reads_still_take_the_lock(monkeypatch):
    monkeypatch.setattr(credentials, "PER_THREAD", False)
    monkeypatch.setattr(fsops.os, "getuid", lambda: 0)
    for name in ("seteuid", "setegid", "setgroups"):
        monkeypatch.setattr(fsops.os, name, lambda _: None)
    with fsops.as_user(1002, 100, "sam", shared=True):
        assert fsops._as_user_lock.locked()


@pytest.mark.parametrize("uid,gid,groups", [(2**32 - 1, 100, [100]), (2**32, 100, [100]), (1001, -1, [100]), (1001, 100, [2**32])])
def test_ids_the_kernel_would_misread_are_refused(uid, gid, groups):
    with pytest.raises(PermissionError):
        credentials.switch_thread(uid, gid, groups)


@pytest.mark.skipif(sys.platform != "linux" or os.getuid() != 0, reason="needs root on Linux")
def test_real_threads_keep_their_own_identity():
    """In a child process: glibc's own calls must never mix with the raw ones."""
    code = """
import os, sys
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0, sys.argv[1]); base = sys.argv[2]
import credentials, fsops
assert credentials.PER_THREAD
os.chmod(base, 0o755)
for uid in (1001, 1002):
    d = f"{base}/{uid}"; os.mkdir(d, 0o700); os.chown(d, uid, uid)
errors = []
def work(me, other):
    for _ in range(300):
        with fsops.as_user(me, me, f"u{me}", shared=True):
            if (os.geteuid(), os.getegid()) != (me, me): errors.append("identity")
            if 0 in os.getgroups(): errors.append("root group kept")
            os.listdir(f"{base}/{me}")
            try: os.listdir(f"{base}/{other}"); errors.append("read another user's folder")
            except PermissionError: pass
        if os.geteuid() != 0: errors.append("not restored")
        os.listdir(f"{base}/{other}")
with ThreadPoolExecutor(8) as pool:
    runs = [pool.submit(work, *p) for p in [(1001, 1002), (1002, 1001)] * 4]
    while not all(r.done() for r in runs):
        if os.geteuid() != 0: errors.append("leaked to the main thread"); break
    for r in runs: r.result()  # raises what the thread raised
assert not errors, set(errors)
"""
    app = str(Path(__file__).resolve().parent.parent / "app")
    # Not tmp_path: only root can enter pytest's folders above it.
    with tempfile.TemporaryDirectory() as base:
        done = subprocess.run([sys.executable, "-c", code, app, base], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr


def test_a_cancelled_size_count_stops(monkeypatch, tmp_path):
    for i in range(30):
        (tmp_path / f"d{i}").mkdir()
    scanned = []
    real = fsops._scan_tree_folder

    def slow(rel, root):
        scanned.append(rel)
        time.sleep(0.02)
        return real(rel, root)

    monkeypatch.setattr(fsops, "_scan_tree_folder", slow)
    fsops._DIR_SIZE_CACHE.clear()
    stop = threading.Event()
    threading.Timer(0.1, stop.set).start()
    with fsops.use_share_root(tmp_path):
        out = fsops.folder_sizes([f"d{i}" for i in range(30)], os.getuid(), os.getgid(), cancelled=stop.is_set)
    assert len(scanned) < 15
    assert len(out["sizes"]) < 15


def test_waiting_for_a_full_count_can_be_cancelled(tmp_path):
    (tmp_path / "big").mkdir()
    stop = threading.Event()
    threading.Timer(0.2, stop.set).start()
    with fsops._dir_size_full_lock, fsops.use_share_root(tmp_path):
        started = time.monotonic()
        fsops.folder_sizes(["big"], os.getuid(), os.getgid(), full=True, cancelled=stop.is_set)
    assert time.monotonic() - started < 2


def test_thumbnails_cannot_use_up_the_threads_listings_need(monkeypatch):
    import anyio
    import main

    release = threading.Event()
    started = threading.Semaphore(0)

    @main._own_threads(main._THUMB_THREADS)
    def slow():
        started.release()
        release.wait(5)

    async def run():
        async with anyio.create_task_group() as tasks:
            for _ in range(60):
                tasks.start_soon(slow)
            await anyio.sleep(0.2)
            with anyio.fail_after(1):
                assert await anyio.to_thread.run_sync(lambda: "listed") == "listed"
            release.set()

    anyio.run(run)


def test_leaving_a_folder_stops_its_size_count(monkeypatch):
    """Over a real connection: middleware sits between the socket and the endpoint."""
    import http.client

    import main
    import uvicorn

    stopped = threading.Event()

    def count(request, path, full, gone):
        for _ in range(100):
            if gone():
                stopped.set()
                break
            time.sleep(0.05)
        return {}

    monkeypatch.setattr(main, "_folder_sizes_for", count)
    server = uvicorn.Server(uvicorn.Config(main.app, port=0, lifespan="off", log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.02)
    try:
        conn = http.client.HTTPConnection("127.0.0.1", server.servers[0].sockets[0].getsockname()[1])
        conn.request("GET", "/api/folder-sizes?path=a")
        time.sleep(0.3)
        assert not stopped.is_set()
        conn.close()
        assert stopped.wait(2)
    finally:
        server.should_exit = True
        thread.join(5)
