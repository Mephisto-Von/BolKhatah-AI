"""Save the khata to a file, or load it back, without the API running.

    cd backend
    python -m app.backup_cli export khata-backup.json
    python -m app.backup_cli import khata-backup.json --yes

Whole-database backups made by the daily job (app/auto_backup.py):

    python -m app.backup_cli snapshot      # save a copy now
    python -m app.backup_cli list          # show saved copies, newest first
    python -m app.backup_cli restore       # put the newest copy back
    python -m app.backup_cli restore FILE  # put a chosen copy back

Restore needs the server stopped first. It keeps the old database as
bolkhata-before-restore-<stamp>.db, so a wrong choice can be undone.

This works straight on the database named by DATABASE_URL (backend/.env), so it is
still usable when uvicorn will not start: a broken laptop, a bad update, a dead
phone. `import` REPLACES the shop's customers, entries and inventory.

The same two functions power GET /api/backup and POST /api/restore, so the file
format is identical.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from sqlalchemy.orm import Session

from . import auto_backup
from .db import SessionLocal, init_db
from .ledger import build_backup, restore_backup
from .models import Shopkeeper
from .schemas import BackupIn


def export_to_file(db: Session, shop: Shopkeeper, path: str) -> dict:
    """Write one shop's khata as JSON. Returns the same data that was written."""
    data = build_backup(db, shop)
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return data


def import_from_file(db: Session, shop: Shopkeeper, path: str) -> dict:
    """Replace one shop's khata with the contents of a backup file."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    payload = BackupIn.model_validate(raw)
    return restore_backup(db, shop, payload)


def _shop(db: Session, shop_id: int) -> Shopkeeper:
    shop = db.get(Shopkeeper, shop_id)
    if shop is None:
        raise SystemExit(f"Shop {shop_id} nahi mila. Pehle seed chalayen: python -m app.seed")
    return shop


def confirm(auto_yes: bool) -> int:
    """0 = go ahead, 1 = the user said no, 2 = refused (no terminal to ask in)."""
    if auto_yes:
        return 0
    print("This REPLACES the current customers, entries and inventory of the shop.")
    if not sys.stdin.isatty():
        print("Refusing without --yes (no terminal to ask in).")
        return 2
    try:
        answer = input("Type 'yes' to continue: ").strip().lower()
    except EOFError:
        print("\nNo answer. Refusing. Use --yes if you are sure.")
        return 2
    if answer != "yes":
        print("Cancelled. Nothing changed.")
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.backup_cli",
        description="Export or restore the BolKhata ledger.",
    )
    parser.add_argument("command", choices=["export", "import", "snapshot", "list", "restore"])
    parser.add_argument(
        "file",
        nargs="?",
        help="Backup file (JSON for export/import, .db for restore; restore uses the newest copy when left out)",
    )
    parser.add_argument("--shop", type=int, default=1, help="Shop id (default 1)")
    parser.add_argument(
        "--yes",
        action="store_true",
        help="Do not ask before replacing the current khata (needed for import)",
    )
    args = parser.parse_args(argv)

    # Whole-database commands work on the file itself, so they run before
    # init_db() and before any shop is loaded.
    if args.command == "snapshot":
        try:
            path = auto_backup.create_backup()
        except auto_backup.BackupError as exc:
            print(exc)
            return 1
        print(f"Backup saved -> {path} ({path.stat().st_size} bytes)")
        return 0

    if args.command == "list":
        copies = auto_backup.list_backups()
        if not copies:
            print("Koi backup nahi mila.")
            return 0
        for copy in copies:
            stamp = datetime.fromtimestamp(copy.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
            print(f"{copy.name}  {stamp}  {copy.stat().st_size} bytes")
        return 0

    if args.command == "restore":
        try:
            target, safety = auto_backup.restore_backup_file(args.file)
        except auto_backup.BackupError as exc:
            print(exc)
            return 1
        print(f"Restored {target}.")
        if safety is not None:
            print(f"Purana database yahan hai: {safety}")
        print("Ab server dobara chalayen.")
        return 0

    if not args.file:
        parser.error(f"{args.command} needs a file")

    init_db()
    with SessionLocal() as db:
        shop = _shop(db, args.shop)

        if args.command == "export":
            data = export_to_file(db, shop, args.file)
            size = Path(args.file).stat().st_size
            print(
                f"Exported '{shop.shop_name}': {data['totals']['customers']} customers, "
                f"{data['totals']['transactions']} entries, {len(data['inventory'])} items "
                f"-> {args.file} ({size} bytes)"
            )
            return 0

        refused = confirm(args.yes)
        if refused:
            return refused

        result = import_from_file(db, shop, args.file)
        print(
            f"Restored '{shop.shop_name}': {result['customers']} customers, "
            f"{result['transactions']} entries, {result['inventory']} items"
        )
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
