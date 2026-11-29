import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
import recycle_purge  # noqa: E402
from recycle_purge import purge_expired  # noqa: E402

DAY = 86400
NOW = 1_800_000_000.0


def mtime_clock(st: os.stat_result) -> float:
    # ctime can't be set from a test, so the tests stand mtime in for it.
    return st.st_mtime


def make(path: Path, age_days: float, *, is_dir: bool = False) -> Path:
    if is_dir:
        path.mkdir(parents=True, exist_ok=True)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x" * 10)
    t = NOW - age_days * DAY
    os.utime(path, (t, t))
    return path


def age(path: Path, age_days: float) -> None:
    t = NOW - age_days * DAY
    os.utime(path, (t, t))


def purge(bin_dir: Path):
    return purge_expired(bin_dir, NOW, 30 * DAY, deleted_at=mtime_clock)


def test_removes_old_file_keeps_new_file(tmp_path):
    old = make(tmp_path / "old.txt", 31)
    new = make(tmp_path / "new.txt", 5)
    report = purge(tmp_path)
    assert not old.exists()
    assert new.exists()
    assert report.removed == 1
    assert report.bytes == 10


def test_recently_recycled_folder_keeps_its_old_contents(tmp_path):
    # A folder recycled 2 days ago: its files keep their original, older times.
    inner = make(tmp_path / "Shows" / "Ep1" / "clip.mov", 200)
    age(tmp_path / "Shows" / "Ep1", 2)
    age(tmp_path / "Shows", 2)
    purge(tmp_path)
    assert inner.exists()


def test_old_folder_removed_whole(tmp_path):
    make(tmp_path / "Camp" / "a" / "b.txt", 90)
    age(tmp_path / "Camp" / "a", 90)
    age(tmp_path / "Camp", 90)
    report = purge(tmp_path)
    assert not (tmp_path / "Camp").exists()
    assert report.removed == 3


def test_new_file_recycled_into_old_tree_survives_with_its_parents(tmp_path):
    # keeptree: #recycle/Shows/ made long ago, a file recycled into it today.
    stale = make(tmp_path / "Shows" / "old.mov", 60)
    fresh = make(tmp_path / "Shows" / "new.mov", 1)
    age(tmp_path / "Shows", 60)
    purge(tmp_path)
    assert not stale.exists()
    assert fresh.exists()
    assert (tmp_path / "Shows").is_dir()


def test_keeps_ugos_desktop_ini_at_bin_root(tmp_path):
    ini = make(tmp_path / "desktop.ini", 400)
    nested = make(tmp_path / "Dir" / "desktop.ini", 400)
    age(tmp_path / "Dir", 400)
    purge(tmp_path)
    assert ini.exists()
    assert not nested.exists()


def test_symlink_removed_not_followed(tmp_path):
    outside = make(tmp_path.parent / f"{tmp_path.name}-outside" / "keep.txt", 400)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    link = bin_dir / "link"
    link.symlink_to(outside.parent, target_is_directory=True)
    t = NOW - 400 * DAY
    os.utime(link, (t, t), follow_symlinks=False)
    purge(bin_dir)
    assert not os.path.lexists(link)
    assert outside.exists()


def test_failure_is_reported_and_others_continue(tmp_path, monkeypatch):
    bad = make(tmp_path / "bad.txt", 40)
    good = make(tmp_path / "good.txt", 40)
    real_unlink = os.unlink

    def flaky(path, *a, **kw):
        if Path(path).name == "bad.txt":
            raise PermissionError("nope")
        return real_unlink(path, *a, **kw)

    monkeypatch.setattr(recycle_purge.os, "unlink", flaky)
    report = purge(tmp_path)
    assert bad.exists()
    assert not good.exists()
    assert len(report.errors) == 1


def test_missing_bin_is_a_no_op(tmp_path):
    report = purge(tmp_path / "nope")
    assert report.removed == 0
    assert report.errors == []


# Admin-set retention ------------------------------------------------------------

import pytest  # noqa: E402

from fastapi import HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402

ORIGIN = "https://drive.example.com"
USERS = {
    "member1": {"username": "member1", "uid": 1001, "gid": 100},
    "admin1": {"username": "admin1", "uid": 1000, "gid": 100},
}


@pytest.fixture
def client(monkeypatch):
    def require_user(request):
        name = request.headers.get("X-Test-User")
        if name not in USERS:
            raise HTTPException(status_code=401, detail="Not authenticated")
        return dict(USERS[name])

    monkeypatch.setattr(main, "_require_user", require_user)
    monkeypatch.setattr(main, "is_nas_admin", lambda name: name == "admin1")
    return TestClient(main.app, base_url=ORIGIN)


def as_(user):
    return {"X-Test-User": user, "Origin": ORIGIN}


def test_retention_defaults_to_30_days():
    assert recycle_purge.get_days() == 30


def test_retention_round_trips_and_rejects_odd_values():
    recycle_purge.set_days(90)
    assert recycle_purge.get_days() == 90
    recycle_purge.set_days(0)
    assert recycle_purge.get_days() == 0
    with pytest.raises(ValueError):
        recycle_purge.set_days(45)


def test_corrupt_settings_file_purges_nothing():
    from config import get_settings

    Path(get_settings().recycle_settings_path).write_text("{not json")
    assert recycle_purge.get_days() == 0


def test_run_daily_uses_setting_and_never_skips(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(recycle_purge, "_share_roots", lambda: [tmp_path])
    monkeypatch.setattr(recycle_purge, "purge_expired",
                        lambda bin_dir, now, max_age_s: calls.append(max_age_s) or recycle_purge.PurgeReport())
    recycle_purge.set_days(0)
    recycle_purge.run_daily()
    assert calls == []
    recycle_purge.set_days(60)
    recycle_purge.run_daily()
    assert calls == [60 * DAY]


def test_settings_api_admin_only(client):
    r = client.get("/api/recycle/settings", headers=as_("member1"))
    assert r.status_code == 200
    assert r.json()["days"] == 30
    assert 0 in r.json()["choices"]
    r = client.post("/api/recycle/settings", data={"days": "7"}, headers=as_("member1"))
    assert r.status_code == 403
    r = client.post("/api/recycle/settings", data={"days": "7"}, headers=as_("admin1"))
    assert r.status_code == 200, r.text
    assert r.json()["days"] == 7
    assert client.get("/api/recycle/settings", headers=as_("member1")).json()["days"] == 7
    r = client.post("/api/recycle/settings", data={"days": "8"}, headers=as_("admin1"))
    assert r.status_code == 400


def test_run_daily_covers_every_shared_folder(tmp_path, monkeypatch):
    import shares

    roots = {name: tmp_path / name for name in ("Family", "Media", "Hidden")}
    for root in roots.values():
        (root / "#recycle").mkdir(parents=True)
        (root / "#recycle" / "old.txt").write_text("x")
    table = {name: {"container_path": root, "browseable": name != "Hidden"} for name, root in roots.items()}
    table["Gone"] = {"container_path": tmp_path / "missing", "browseable": True}
    monkeypatch.setattr(shares, "_load_samba_shares", lambda: table)
    monkeypatch.setattr(recycle_purge.time, "time", lambda: 10**10)
    recycle_purge.set_days(7)
    report = recycle_purge.run_daily()
    assert report.removed == 3
    assert not any((root / "#recycle" / "old.txt").exists() for root in roots.values())


def test_symlinked_bin_is_never_followed(tmp_path):
    outside = tmp_path / "Other share"
    outside.mkdir()
    (outside / "precious.txt").write_text("keep me")
    share = tmp_path / "share"
    share.mkdir()
    (share / "#recycle").symlink_to(outside, target_is_directory=True)
    report = purge(share / "#recycle")
    assert report.removed == 0
    assert (outside / "precious.txt").read_text() == "keep me"


def test_existing_installs_keep_recycle_forever_on_upgrade(tmp_path, monkeypatch):
    from config import get_settings

    monkeypatch.setattr(get_settings(), "config_dir", str(tmp_path))
    (tmp_path / "settings.json").write_text("{}")
    recycle_purge.keep_existing_installs_forever()
    assert recycle_purge.get_days() == 0


def test_new_installs_start_at_the_default(tmp_path, monkeypatch):
    from config import get_settings

    monkeypatch.setattr(get_settings(), "config_dir", str(tmp_path))
    recycle_purge.keep_existing_installs_forever()
    assert recycle_purge.get_days() == 30
    recycle_purge.set_days(90)
    (tmp_path / "settings.json").write_text("{}")
    recycle_purge.keep_existing_installs_forever()
    assert recycle_purge.get_days() == 90
