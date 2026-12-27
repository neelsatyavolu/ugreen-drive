"""The live host passwd decides who exists; the container's copy goes stale."""
import pwd
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
import users  # noqa: E402

GONE = pwd.struct_passwd(("alex", "x", 1001, 100, "alex@example.org", "/home/alex", "/bin/sh"))


@pytest.fixture
def host(tmp_path, monkeypatch):
    """The container still knows alex; the host file is whatever a test writes."""
    path = tmp_path / "passwd"
    monkeypatch.setattr(users, "_HOST_PASSWD", path)
    monkeypatch.setattr(users.pwd, "getpwnam", lambda name: {"alex": GONE}[name])
    monkeypatch.setattr(users.pwd, "getpwall", lambda: [GONE])
    monkeypatch.setattr(users.runtime_settings, "identities", lambda: {"alex@example.org": "alex"})
    return path


def test_deleted_user_is_gone_even_if_the_container_still_lists_them(host):
    host.write_text("sam:x:1002:100::/home/sam:/bin/sh\n")
    assert users._pwd_user("alex") is None
    assert users.linux_user_exists("alex") is False
    assert users.linux_user_by_email("alex@example.org") is None
    assert users.resolve_nas_user("alex@example.org") is None


@pytest.mark.parametrize("content", [None, ""])
def test_container_accounts_are_used_without_a_host_file(host, content):
    if content is not None:
        host.write_text(content)
    assert users._pwd_user("alex").pw_uid == 1001
    assert users.linux_user_by_email("alex@example.org").pw_name == "alex"
    assert users._pwd_user("nobody-here") is None
