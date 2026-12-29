"""Folder sizes in the web app's list: exact for huge folders, without stalling the Drive."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))

import fsops  # noqa: E402
from test_cli_api import client, web_user  # noqa: E402,F401


@pytest.fixture()
def share(tmp_path):
    fsops._DIR_SIZE_CACHE.clear()
    root = tmp_path / "share"
    for i in range(6):
        (root / "Mac" / f"d{i}" / "deep").mkdir(parents=True)
        (root / "Mac" / f"d{i}" / "deep" / "f.bin").write_bytes(b"x" * 100)
    (root / "Mac" / ".DS_Store").write_bytes(b"junk")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "big.bin").write_bytes(b"x" * 5000)
    (root / "Mac" / "link").symlink_to(outside)
    with fsops.use_share_root(root):
        yield root


def test_size_is_exact_and_does_not_follow_links(share):
    link = (share / "Mac" / "link").lstat().st_size
    assert fsops.folder_sizes(["Mac", "nope"], 0, 0) == {"sizes": {"Mac": {"size": 600 + link, "incomplete": False}}}


def test_count_has_no_item_limit():
    assert not hasattr(fsops, "_DIR_SIZE_MAX_ENTRIES")


def test_lock_is_released_during_a_long_count(share, monkeypatch):
    held = []
    real = fsops.as_user
    monkeypatch.setattr(fsops, "as_user", lambda *a, **kw: held.append(1) or real(*a, **kw))
    monkeypatch.setattr(fsops, "_TREE_HOLD_S", 0)
    fsops.folder_sizes(["Mac"], 0, 0)
    assert len(held) > 13  # 13 folders, each its own turn


def test_full_count_replaces_a_partial_one(share):
    quick = fsops.folder_sizes(["Mac"], 0, 0, per_dir_budget_s=0)
    assert quick["sizes"]["Mac"]["incomplete"] is True
    assert fsops.folder_sizes(["Mac"], 0, 0)["sizes"]["Mac"]["incomplete"] is True  # cached
    size = 600 + (share / "Mac" / "link").lstat().st_size
    full = {"sizes": {"Mac": {"size": size, "incomplete": False}}}
    assert fsops.folder_sizes(["Mac"], 0, 0, full=True) == full
    assert fsops.folder_sizes(["Mac"], 0, 0) == full


def test_a_slow_count_is_remembered_longer():
    fsops._dir_size_cache_set("slow", 1, False, took_s=60)
    fsops._dir_size_cache_set("fast", 1, False, took_s=0.1)
    assert fsops._DIR_SIZE_CACHE["slow"][0] - fsops._DIR_SIZE_CACHE["fast"][0] > 1000


def test_endpoint_takes_full(client):  # noqa: F811
    fsops._DIR_SIZE_CACHE.clear()
    (client.share_root / "Mac").mkdir()
    (client.share_root / "Mac" / "a").write_bytes(b"abc")
    res = client.get("/api/folder-sizes?path=Mac&full=1")
    assert res.json()["sizes"] == {"Mac": {"size": 3, "incomplete": False}}


def test_sizes_are_not_shared_between_people(share):
    fsops.folder_sizes(["Mac"], 1001, 100)
    (share / "Mac" / "new.bin").write_bytes(b"x" * 1000)
    first, second = (fsops.folder_sizes(["Mac"], uid, 100)["sizes"]["Mac"]["size"] for uid in (1001, 1002))
    assert second == first + 1000


def test_a_disk_error_is_not_an_exact_size(share, monkeypatch):
    real = fsops._scan_tree_folder

    def scan(rel, root):
        if rel == "Mac/d1":
            raise OSError(5, "Input/output error")
        return real(rel, root)

    monkeypatch.setattr(fsops, "_scan_tree_folder", scan)
    assert fsops.folder_sizes(["Mac"], 0, 0)["sizes"]["Mac"]["incomplete"] is True
