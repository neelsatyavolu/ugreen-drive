"""Daily purge of anything that has sat in a shared folder's `#recycle` too long.

UGOS Samba's recycle module has no expiry, so nothing leaves the bin unless
someone empties it. This removes what was deleted more than N days ago, where
N is set by a NAS admin in the Recycle view (default 30, or never) and
applies to every shared folder's bin.

When something was deleted: moving a file or folder into the bin (a rename)
sets its ctime, but the files inside a recycled folder keep their old ones.
So an entry counts as deleted at the newest ctime of itself and every folder
above it inside the bin. Folders also get a newer ctime whenever something
else lands in them, which only ever keeps things longer, never shorter.

`purge_expired` takes the clock and the time source as arguments so tests can
drive it. `start_worker` runs it once a day at 04:00 server time in a
background thread (main process only).
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import os
import stat
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import fsops
from config import get_settings

log = logging.getLogger("ugreen_drive.recycle_purge")

DAY_S = 86400
RUN_AT_HOUR = 4
# UGOS keeps its own desktop.ini at the bin root; leave it alone.
KEEP_AT_ROOT = frozenset({"desktop.ini"})

DeletedAt = Callable[[os.stat_result], float]


def seconds_until(hour: int, at: dt.datetime) -> float:
    """Seconds from `at` to the next `hour`:00 (a full day when it is exactly that time)."""
    target = at.replace(hour=hour, minute=0, second=0, microsecond=0)
    if target <= at:
        target += dt.timedelta(days=1)
    return (target - at).total_seconds()


@dataclass
class PurgeReport:
    removed: int = 0
    bytes: int = 0
    errors: list[str] = field(default_factory=list)


def _ctime(st: os.stat_result) -> float:
    return st.st_ctime


_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)


def _list(dir_fd: int) -> list[tuple[str, os.stat_result]]:
    """Snapshot a folder's entries and their stats (never following links) before anything is removed."""
    with fsops.as_root():
        # scandir on a descriptor: entries are read relative to the folder that was
        # opened, so a folder swapped for a symlink mid-run can't redirect the walk.
        with os.scandir(os.dup(dir_fd)) as it:
            return [(e.name, e.stat(follow_symlinks=False)) for e in it]


def _open_dir(name: str | Path, dir_fd: int | None = None) -> int:
    with fsops.as_root():
        return os.open(name, _DIR_FLAGS, dir_fd=dir_fd)


def _purge_dir(dir_fd: int, label: str, newest: float, cutoff: float, deleted_at: DeletedAt,
               report: PurgeReport, *, at_root: bool = False) -> bool:
    """Purge expired entries in the open folder `dir_fd`. True when it is left empty.

    Every step is relative to an already-open folder descriptor and refuses to
    follow symlinks (O_NOFOLLOW for folders, unlink for links), so the purge,
    which runs as root, only ever deletes inside the bin it started from.
    """
    try:
        entries = _list(dir_fd)
    except OSError as e:
        report.errors.append(f"{label}: {e}")
        return False
    left = 0
    for name, st in entries:
        child = f"{label}/{name}"
        if at_root and name in KEEP_AT_ROOT:
            left += 1
            continue
        when = max(newest, deleted_at(st))
        if stat.S_ISDIR(st.st_mode):
            try:
                child_fd = _open_dir(name, dir_fd)
            except OSError as e:  # replaced by a link or removed since the listing
                report.errors.append(f"{child}: {e}")
                left += 1
                continue
            try:
                emptied = _purge_dir(child_fd, child, when, cutoff, deleted_at, report)
            finally:
                os.close(child_fd)
            if not (emptied and when < cutoff and _remove(child, lambda: os.rmdir(name, dir_fd=dir_fd), 0, report)):
                left += 1
        elif not (when < cutoff and _remove(child, lambda: os.unlink(name, dir_fd=dir_fd), st.st_size, report)):
            left += 1
    return left == 0


def _remove(label: str, op: Callable[[], None], size: int, report: PurgeReport) -> bool:
    try:
        with fsops.as_root():
            op()
    except OSError as e:
        report.errors.append(f"{label}: {e}")
        return False
    report.removed += 1
    report.bytes += size
    return True


def purge_expired(bin_dir: Path, now: float, max_age_s: float,
                  deleted_at: DeletedAt = _ctime) -> PurgeReport:
    """Remove every entry in `bin_dir` deleted more than `max_age_s` ago.

    A `#recycle` that is a symlink (or anything but a real folder) is skipped:
    anyone who can write to a share could otherwise point it somewhere else.
    """
    report = PurgeReport()
    try:
        root_fd = _open_dir(bin_dir)
    except FileNotFoundError:
        return report
    except OSError as e:
        if os.path.islink(bin_dir):
            log.warning("Recycle purge skipped %s: it is a symlink", bin_dir)
        else:
            report.errors.append(f"{bin_dir}: {e}")
        return report
    try:
        _purge_dir(root_fd, str(bin_dir), 0.0, now - max_age_s, deleted_at, report, at_root=True)
    finally:
        os.close(root_fd)
    return report


# Admin-set retention ------------------------------------------------------------
# A small JSON file on the root-only /config mount; 0 days means never purge.

CHOICES = (0, 7, 14, 30, 60, 90, 180, 365)
DEFAULT_DAYS = 30


def _settings_path() -> Path:
    return Path(get_settings().recycle_settings_path)


def get_days() -> int:
    """Days an entry stays in the bin before the purge removes it (0 = never)."""
    try:
        with fsops.as_root():
            data = json.loads(_settings_path().read_text())
        days = int(data["days"])
    except FileNotFoundError:
        return DEFAULT_DAYS
    except (OSError, ValueError, TypeError, KeyError) as e:
        # It may have said "never": don't delete anything on a guess.
        log.warning("Recycle settings unreadable (%s); not purging until an admin saves them", e)
        return 0
    return days if days in CHOICES else 0


def set_days(days: int, by: str = "") -> int:
    if days not in CHOICES:
        raise ValueError(f"Choose one of: {', '.join(map(str, CHOICES))} days")
    path = _settings_path()
    tmp = path.with_name(f"{path.name}.{threading.get_ident()}.tmp")  # two saves can overlap
    try:
        with fsops.as_root():
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps({"days": days}))
            os.replace(tmp, path)
    except OSError:
        log.exception("Could not save Recycle settings to %s", path)
        raise
    log.info("Recycle auto-delete set to %d days by %s", days, by or "?")
    return days


def _share_roots() -> list[Path]:
    """Every shared folder's root on disk, hidden ones included (personal folders are left to their owners)."""
    import shares  # local import: shares pulls in settings that tests patch late

    roots: list[Path] = []
    for share, meta in shares._load_samba_shares().items():
        root = Path(meta["container_path"])
        if root.is_dir() and root not in roots:
            roots.append(root)
        elif not root.is_dir():
            log.info("Recycle purge skipped share %s: %s is not a folder", share, root)
    return roots


def keep_existing_installs_forever() -> None:
    """Drives that were running before auto-delete existed keep Recycle forever until an
    admin picks a period; new installs start at the default. An install counts as
    existing when an admin has already saved Settings (settings.json)."""
    path = _settings_path()
    config = Path(get_settings().config_dir)
    try:
        with fsops.as_root():
            existing = not path.exists() and (config / "settings.json").exists()
    except OSError:
        return
    if existing:
        set_days(0, by="upgrade (kept Recycle as it was)")


def run_daily() -> PurgeReport | None:
    days = get_days()
    if days == 0:
        log.info("Recycle purge: off (admin set to never)")
        return None
    report = PurgeReport()
    now = time.time()
    for root in _share_roots():
        part = purge_expired(root / fsops.RECYCLE_NAME, now, max_age_s=days * DAY_S)
        report.removed += part.removed
        report.bytes += part.bytes
        report.errors.extend(part.errors)
    log.info("Recycle purge (%d days): removed %d entries (%d bytes), %d errors",
             days, report.removed, report.bytes, len(report.errors))
    for err in report.errors[:20]:
        log.warning("Recycle purge could not remove %s", err)
    return report


# Scheduling ---------------------------------------------------------------------

_stop = threading.Event()
_worker: threading.Thread | None = None


def start_worker() -> bool:
    """Run the purge every day at 04:00 server time. False when disabled."""
    global _worker
    if not get_settings().recycle_purge_enabled:
        return False
    keep_existing_installs_forever()
    _stop.clear()

    def run() -> None:
        while not _stop.wait(seconds_until(RUN_AT_HOUR, dt.datetime.now())):
            try:
                run_daily()
            except Exception:
                log.exception("Recycle purge failed; will retry tomorrow")

    _worker = threading.Thread(target=run, name="recycle-purge", daemon=True)
    _worker.start()
    return True


def stop_worker() -> None:
    _stop.set()
    if _worker:
        _worker.join(timeout=20)
