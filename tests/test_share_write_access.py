"""File-changing routes honour the write list UGOS keeps for a shared folder."""
import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
import main  # noqa: E402


@pytest.fixture
def refused():
    return {"Documents"}


@pytest.fixture
def client(tmp_path, monkeypatch, refused):
    root = tmp_path / "share"
    (root / "sub").mkdir(parents=True)
    (root / "#recycle").mkdir()
    (root / "#recycle" / "old.txt").write_text("old")
    (root / "notes.txt").write_text("hello")
    user = {"uid": os.getuid(), "gid": os.getgid(), "username": "alex"}
    monkeypatch.setattr(main, "_require_user", lambda request: user)
    monkeypatch.setattr(main, "is_nas_admin", lambda name: True)
    monkeypatch.setattr(main, "normalize_share_for_user", lambda requested, *a: requested or "Documents")
    monkeypatch.setattr(main, "share_path", lambda share: root)
    monkeypatch.setattr(main, "write_refused", lambda share, *a: share in refused)
    test_client = TestClient(main.app)
    test_client.root = root
    return test_client


def _tree(root):
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*"))


CHANGES = {
    "mkdir": ("/api/mkdir", {"data": {"path": "", "name": "new"}}),
    "rename": ("/api/rename", {"data": {"path": "notes.txt", "new_name": "b.txt"}}),
    "move": ("/api/move", {"data": {"path": "notes.txt", "dest": "sub"}}),
    "delete": ("/api/delete", {"data": {"path": "notes.txt"}}),
    "empty recycle": ("/api/recycle/empty", {}),
    "upload": ("/api/upload", {"data": {"path": ""}, "files": {"file": ("up.txt", b"data")}}),
    "chunked upload": ("/api/upload/init", {"data": {"path": "made/for/it", "name": "up.txt", "size": "4"}}),
}


@pytest.mark.parametrize("change", CHANGES)
def test_read_only_member_cannot_change_a_share(client, change):
    before = _tree(client.root)
    url, body = CHANGES[change]
    res = client.post(url, **body)
    assert res.status_code == 403, res.text
    assert res.json()["detail"] == main.READ_ONLY_SHARE
    assert _tree(client.root) == before


@pytest.mark.parametrize("change", CHANGES)
def test_members_who_may_write_still_can(client, refused, change):
    refused.clear()
    url, body = CHANGES[change]
    assert client.post(url, **body).status_code == 200


def test_read_only_member_can_still_read(client):
    assert client.get("/api/files").status_code == 200
    assert client.get("/api/download", params={"path": "notes.txt"}).content == b"hello"


def test_upload_cannot_finish_in_a_share_that_became_read_only(client, refused):
    """The share recorded at init counts, whatever share the finishing request names."""
    refused.clear()
    started = client.post("/api/upload/init", data={"path": "", "name": "up.txt", "size": "4"}).json()
    put = client.put("/api/upload/chunk", params={"upload_id": started["upload_id"], "index": 0}, content=b"data")
    assert put.status_code == 200, put.text
    refused.add("Documents")
    done = client.post("/api/upload/complete", params={"share": "Other"}, data={"upload_id": started["upload_id"]})
    assert done.status_code == 403
    assert not (client.root / "up.txt").exists()
    assert client.post("/api/upload/abort", data={"upload_id": started["upload_id"]}).status_code == 200


def test_a_change_never_lands_in_another_share(client, refused, monkeypatch):
    """An unavailable share falls back to the default one for browsing, not for changes."""
    refused.clear()
    monkeypatch.setattr(main, "normalize_share_for_user", lambda *a: "Documents")
    res = client.post("/api/delete", data={"path": "notes.txt"}, headers={"X-Drive-Share": "Photos"})
    assert res.status_code == 404
    assert (client.root / "notes.txt").exists()
    assert client.post("/api/delete", data={"path": "notes.txt"}).status_code == 200  # no share named
