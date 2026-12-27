"""The recursive listing Mac backup checks the Drive with."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))

import fsops  # noqa: E402
from test_cli_api import bearer, client, login, web_user  # noqa: E402,F401


@pytest.fixture()
def tree(tmp_path):
    root = tmp_path / "drive"
    (root / "Mac" / "a" / "b").mkdir(parents=True)
    (root / "Mac" / "empty").mkdir()
    (root / "Mac" / "#recycle").mkdir()
    (root / "Mac" / "#recycle" / "old.txt").write_bytes(b"old")
    (root / "Mac" / "top.txt").write_bytes(b"top")
    (root / "Mac" / ".DS_Store").write_bytes(b"junk")
    (root / "Mac" / "a" / "b" / "deep.txt").write_bytes(b"deep")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_bytes(b"secret")
    (root / "Mac" / "link").symlink_to(outside)
    return root


def walk(root, rel="Mac", **kwargs):
    with fsops.use_share_root(root):
        chunks = fsops.stream_tree(rel, uid=0, gid=0, **kwargs)
    # Read outside use_share_root, like a streamed response is.
    return [json.loads(line) for line in b"".join(chunks).splitlines()]


def folders_of(lines):
    return {line["dir"]: line for line in lines if "dir" in line}


def test_tree_matches_folder_by_folder_listings(tree):
    lines = walk(tree)
    assert lines[-1] == {"done": True}
    folders = folders_of(lines)
    assert set(folders) == {"Mac", "Mac/a", "Mac/a/b", "Mac/empty"}
    with fsops.use_share_root(tree):
        for rel, line in folders.items():
            items = fsops.list_dir(rel, uid=0, gid=0)["items"]
            assert sorted(line["dirs"]) == sorted(i["name"] for i in items if i["is_dir"])
            assert sorted(line["files"]) == sorted([i["name"], i["size"], i["mtime_ns"]] for i in items if not i["is_dir"])


def test_tree_does_not_follow_symlinks_or_open_the_recycle_bin(tree):
    text = json.dumps(walk(tree))
    assert "secret.txt" not in text and "old.txt" not in text
    assert "#recycle" in folders_of(walk(tree))["Mac"]["dirs"]


def test_tree_releases_the_credential_lock_between_batches(tree, monkeypatch):
    holds = []
    real = fsops.as_user

    def counting(uid, gid, username=None):
        holds.append(1)
        return real(uid, gid, username)

    monkeypatch.setattr(fsops, "as_user", counting)
    walk(tree, hold_s=0)
    assert len(holds) == 1 + 4  # the check, then one per folder when each uses up its time


def test_tree_skips_a_folder_deleted_during_the_walk(tree):
    with fsops.use_share_root(tree):
        chunks = fsops.stream_tree("Mac", uid=0, gid=0, hold_s=0)
    lines = [next(chunks)]
    (tree / "Mac" / "empty").rmdir()
    lines += list(chunks)
    parsed = [json.loads(line) for line in b"".join(lines).splitlines()]
    assert "Mac/empty" not in folders_of(parsed) and parsed[-1] == {"done": True}


def test_tree_never_leaves_the_share_when_a_parent_becomes_a_symlink(tree, tmp_path):
    (tmp_path / "outside" / "b").mkdir()
    (tmp_path / "outside" / "b" / "secret2.txt").write_bytes(b"s")
    with fsops.use_share_root(tree):
        chunks = fsops.stream_tree("Mac", uid=0, gid=0, hold_s=0)
    out = b""
    for chunk in chunks:
        out += chunk
        if b'"dir":"Mac/a"' in chunk:
            (tree / "Mac" / "a").rename(tree / "moved")
            (tree / "Mac" / "a").symlink_to(tmp_path / "outside")
    assert b"secret2.txt" not in out


def test_tree_says_so_when_a_folder_cannot_be_read(tree, monkeypatch):
    real = fsops._scan_tree_folder

    def refuse(rel, *args):
        if rel == "Mac/a/b":
            raise PermissionError(13, "Permission denied")
        return real(rel, *args)

    monkeypatch.setattr(fsops, "_scan_tree_folder", refuse)
    last = walk(tree)[-1]
    assert last["status"] == 403 and "Mac/a/b" in last["error"]


def test_tree_survives_names_that_are_not_utf8(tree):
    try:
        os.mkdir(os.fsencode(tree) + b"/Mac/bad-\xff")
    except OSError:
        pytest.skip("this filesystem only takes UTF-8 names")
    assert walk(tree)[-1] == {"done": True}


def test_tree_missing_folder_and_file(tree):
    for rel, status in (("nope", 404), ("Mac/top.txt", 400)):
        with pytest.raises(fsops.FSError) as ei:
            walk(tree, rel)
        assert ei.value.status == status


def test_tree_endpoint(client, web_user):  # noqa: F811
    (client.share_root / "Mac").mkdir()
    (client.share_root / "Mac" / "a.txt").write_text("a")
    headers = bearer(login(client)["token"])
    web_user["user"] = None
    assert client.get("/api/tree?path=Mac").status_code == 401
    res = client.get("/api/tree?path=Mac", headers=headers)
    assert res.status_code == 200
    lines = [json.loads(line) for line in res.text.splitlines()]
    assert lines[0]["dir"] == "Mac" and lines[0]["files"][0][:2] == ["a.txt", 1] and lines[-1] == {"done": True}
    assert client.get("/api/tree?path=nope", headers=headers).status_code == 404


def test_tree_backslash_path_stays_in_the_share(tree, tmp_path):
    # "\\etc" is an ordinary file name on Linux; it must never turn into /etc.
    escape = os.fspath(tmp_path / "outside").replace("/", "\\")
    with pytest.raises(fsops.FSError) as ei:
        walk(tree, escape)
    assert ei.value.status == 404
    (tree / "\\etc").mkdir()
    assert set(folders_of(walk(tree, "\\etc"))) == {"\\etc"}


def test_tree_with_an_unreadable_entry_is_not_complete(tree, monkeypatch):
    class Broken:
        name = "a.txt"

        def is_dir(self, follow_symlinks):
            raise OSError(5, "Input/output error")

    class Scan(list):
        __enter__ = lambda self: self  # noqa: E731
        __exit__ = lambda self, *a: None  # noqa: E731

    monkeypatch.setattr(fsops.os, "scandir", lambda fd: Scan([Broken()]))
    last = walk(tree)[-1]
    assert last["status"] == 500 and "done" not in last
