"""Switch the calling thread, and only it, to a NAS user.

Linux credentials belong to a thread. glibc's seteuid() and friends copy every
change to all threads of the process, so with them only one request at a time
could touch files, and opening a folder waited behind whatever else was running.
The raw system calls change just the calling thread.

Never mix the two in one process: glibc aborts when its threads disagree.
"""

from __future__ import annotations

import ctypes
import os
import platform
import sys

# (setgroups, setresuid, setresgid)
_CALLS = {
    "x86_64": (116, 117, 119),
    "aarch64": (159, 147, 149),
}
_numbers = _CALLS.get(platform.machine()) if sys.platform == "linux" and sys.maxsize > 2**32 else None
PER_THREAD = _numbers is not None

if PER_THREAD:
    _syscall = ctypes.CDLL(None, use_errno=True).syscall
    _syscall.restype = ctypes.c_long


def _call(number: int, *args: object) -> None:
    if _syscall(ctypes.c_long(number), *args) != 0:
        err = ctypes.get_errno()
        raise OSError(err, os.strerror(err))


def switch_thread(uid: int, gid: int, groups: list[int]) -> None:
    """Effective uid / gid and groups of the calling thread. The real uid stays root's."""
    # The kernel would read these as "leave it alone" (-1) or cut them down to 32 bits,
    # and either could leave the thread as root.
    if not all(0 <= i < 0xFFFFFFFF for i in (uid, gid, *groups)):
        raise PermissionError("Not a usable NAS account id")
    setgroups, setresuid, setresgid = _numbers
    keep = ctypes.c_long(-1)
    # Only root may set groups, so become root first and drop to the user last.
    _call(setresuid, keep, ctypes.c_long(0), keep)
    _call(setgroups, ctypes.c_long(len(groups)), (ctypes.c_uint32 * len(groups))(*groups))
    _call(setresgid, keep, ctypes.c_long(gid), keep)
    if uid != 0:
        _call(setresuid, keep, ctypes.c_long(uid), keep)


def thread_groups(name: str | None, uid: int, gid: int) -> list[int]:
    """The user's groups from the container's own files, when the NAS's aren't mounted."""
    if not name:
        return [gid]
    try:
        return os.getgrouplist(name, gid)
    except (OSError, KeyError):
        return [gid]
