"""A daily copy of the khata database, and a simple way to put it back.

Why: one disk failure would lose every shop's ledger. The server now writes a
full copy of bolkhata.db into backend/backups/ once a day, and keeps the newest
14 copies. A copy is made with SQLite's own backup call, so it is safe while the
server is running and includes rows still in the -wal file.

Put a copy back with:
    python -m app.backup_cli restore            # newest copy
    python -m app.backup_cli restore FILE.db    # one chosen copy

Restore refuses while the server is running, checks the file first, and saves
the current database as bolkhata-before-restore-<stamp>.db before it overwrites
anything. So a wrong choice can be undone by hand.
"""

from __future__ import annotations

import logging
import shutil
import socket
import sqlite3
import threading
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy.engine import make_url

from .config import settings

logger = logging.getLogger("bolkhata.backup")

PREFIX = "bolkhata-"
SUFFIX = ".db"
POLL_SECONDS = 600  # look at the clock every 10 minutes
NEEDED_TABLES = {"shopkeepers", "customers", "transactions"}


class BackupError(RuntimeError):
    """A backup or restore problem with a message a shopkeeper can read."""


def db_path() -> Path:
    """The SQLite file named by DATABASE_URL."""
    url = make_url(settings.database_url)
    if not url.drivername.startswith("sqlite") or not url.database or url.database == ":memory:":
        raise BackupError("Auto backup SQLite file ke liye hai. DATABASE_URL SQLite file nahi hai.")
    return Path(url.database)


def backup_dir() -> Path:
    """Folder that holds the copies. Next to the database unless BACKUP_DIR is set."""
    folder = Path(settings.backup_dir) if settings.backup_dir else db_path().parent / "backups"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def list_backups() -> list[Path]:
    """Saved copies, newest first."""
    return sorted(backup_dir().glob(f"{PREFIX}*{SUFFIX}"), reverse=True)


def latest_backup() -> Path | None:
    found = list_backups()
    return found[0] if found else None


def create_backup(now: datetime | None = None, keep: int | None = None) -> Path:
    """Write one full copy of the database and prune old copies. Returns its path."""
    source = db_path()
    if not source.exists():
        raise BackupError(f"Database file mila nahi: {source}")
    stamp = (now or datetime.now()).strftime("%Y-%m-%d_%H%M%S")
    target = backup_dir() / f"{PREFIX}{stamp}{SUFFIX}"
    if target.exists():
        # A second backup in the same second would overwrite the first.
        target = target.with_name(f"{PREFIX}{stamp}-{datetime.now().microsecond}{SUFFIX}")

    src = sqlite3.connect(str(source), timeout=30)
    try:
        dst = sqlite3.connect(str(target))
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()

    _prune(keep if keep is not None else settings.backup_keep)
    logger.info("Khata backup saved: %s (%s bytes)", target, target.stat().st_size)
    return target


def _prune(keep: int) -> None:
    """Delete the oldest copies and keep the newest `keep`."""
    if keep < 1:
        return
    for old in list_backups()[keep:]:
        try:
            old.unlink()
        except OSError:  # a locked file must not stop the new backup from counting
            logger.warning("Purana backup delete nahi hua: %s", old)


def backup_is_due(now: datetime | None = None) -> bool:
    """True when there is no copy yet, or the newest one is older than the interval."""
    if not db_path().exists():
        return False
    newest = latest_backup()
    if newest is None:
        return True
    age = (now or datetime.now()) - datetime.fromtimestamp(newest.stat().st_mtime)
    return age >= timedelta(hours=settings.backup_interval_hours)


def run_due_backup(now: datetime | None = None) -> Path | None:
    """Make a backup when one is due. Never raises; returns the new path or None."""
    if not settings.backup_enabled or settings.backup_interval_hours <= 0:
        return None
    try:
        if not backup_is_due(now):
            return None
        return create_backup(now=now)
    except Exception as exc:  # the server must keep serving even if the disk is full
        logger.error("Backup nahi ban saka: %s", exc)
        return None


def _looks_like_khata(path: Path) -> bool:
    """True for a readable SQLite file that has the BolKhata tables."""
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            names = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not NEEDED_TABLES <= names:
                return False
            con.execute("SELECT COUNT(*) FROM customers").fetchone()
            return True
        finally:
            con.close()
    except sqlite3.Error:
        return False


def _server_is_running(host: str = "127.0.0.1", port: int = 8000) -> bool:
    """True when something accepts a connection on the local API port."""
    for family, socktype, proto, _canon, addr in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM):
        try:
            with socket.socket(family, socktype, proto) as probe:
                probe.settimeout(0.5)
                probe.connect(addr)
                return True
        except OSError:
            continue
    return False


def restore_backup_file(path: str | Path | None = None) -> tuple[Path, Path | None]:
    """Put a saved copy back as the live database.

    Returns (database path, safety copy path). The safety copy holds what was
    live before this restore, so a mistake can be undone by hand.
    """
    if _server_is_running():
        raise BackupError(
            "Server abhi chal raha hai. Pehle server band karen (Ctrl+C), phir restore chalayen."
        )
    chosen = Path(path) if path else latest_backup()
    if chosen is None:
        raise BackupError("Koi backup file nahi mili. Pehle snapshot banayen.")
    if not chosen.exists():
        raise BackupError(f"Backup file mila nahi: {chosen}")
    if not _looks_like_khata(chosen):
        raise BackupError(f"Yeh BolKhata ka backup nahi hai: {chosen}")

    target = db_path()
    safety: Path | None = None
    if target.exists():
        stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
        safety = target.with_name(f"{target.stem}-before-restore-{stamp}{target.suffix}")
        shutil.copy2(target, safety)

    shutil.copy2(chosen, target)
    # Rows left in the old log files would fight the restored file.
    for extra in (target.with_name(target.name + "-wal"), target.with_name(target.name + "-shm")):
        extra.unlink(missing_ok=True)
    logger.info("Khata restored from %s (safety copy: %s)", chosen, safety)
    return target, safety


_stop = threading.Event()
_thread: threading.Thread | None = None


def _loop() -> None:
    while not _stop.is_set():
        run_due_backup()
        _stop.wait(POLL_SECONDS)


def start_scheduler() -> threading.Thread | None:
    """Start the once-a-day backup loop. Returns the thread, or None when off."""
    global _thread
    if not settings.backup_enabled or settings.backup_interval_hours <= 0:
        return None
    if _thread is not None and _thread.is_alive():
        return _thread
    try:
        db_path()
    except BackupError as exc:
        logger.warning("Auto backup band: %s", exc)
        return None
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="bolkhata-backup", daemon=True)
    _thread.start()
    return _thread


def stop_scheduler() -> None:
    """Ask the backup loop to stop (used by tests)."""
    _stop.set()
