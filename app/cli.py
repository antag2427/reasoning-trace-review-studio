import argparse
from getpass import getpass
from pathlib import Path

from sqlalchemy import select

from app.backup import create_backup, database_path, restore_backup, verify_backup
from app.database import SessionLocal
from app.models import User
from app.security import hash_password


def bootstrap_admin(username: str) -> None:
    username = username.strip().lower()
    if not username or len(username) > 80 or any(ch.isspace() for ch in username):
        raise SystemExit("Username must be 1–80 characters with no whitespace.")
    password = getpass("New admin password (minimum 12 characters): ")
    confirmation = getpass("Confirm password: ")
    if password != confirmation: raise SystemExit("Passwords do not match.")
    try: encoded = hash_password(password)
    except ValueError as exc: raise SystemExit(str(exc)) from exc
    with SessionLocal() as db:
        if db.scalar(select(User.id).where(User.account_type == "local_account").limit(1)):
            raise SystemExit("An account already exists. Use the authenticated admin workflow to add users.")
        user = User(username=username, password_hash=encoded, role="admin", export_label="Administrator", account_type="local_account", is_active=True)
        db.add(user); db.commit()
    print(f"Administrator '{username}' created. Sign in at /login.")


def main():
    parser = argparse.ArgumentParser(prog="rtrs")
    sub = parser.add_subparsers(dest="command", required=True)
    bootstrap = sub.add_parser("bootstrap-admin", help="Create the first administrator (one-time only)")
    bootstrap.add_argument("--username", required=True)
    backup = sub.add_parser("backup", help="Create a verified online SQLite backup")
    backup.add_argument("--output", required=True)
    backup.add_argument("--overwrite", action="store_true")
    verify = sub.add_parser("verify-backup", help="Verify a SQLite backup and optional SHA-256 manifest")
    verify.add_argument("--file", required=True)
    restore = sub.add_parser("restore", help="Restore a verified SQLite backup into the configured database")
    restore.add_argument("--file", required=True)
    restore.add_argument("--replace-existing", action="store_true")
    args = parser.parse_args()
    if args.command == "bootstrap-admin":
        bootstrap_admin(args.username)
    elif args.command == "backup":
        try:
            manifest = create_backup(database_path(), Path(args.output), args.overwrite)
            print(f"Backup created: {args.output}")
            print(f"SHA-256: {manifest['sha256']}")
        except (OSError, RuntimeError, ValueError) as exc:
            raise SystemExit(f"Backup failed: {exc}") from exc
    elif args.command == "verify-backup":
        try:
            result = verify_backup(Path(args.file))
            print(f"Backup verified: {result['path']}")
            print(f"SHA-256: {result['sha256']}")
            print(f"SQLite integrity: {result['sqlite_integrity']}; foreign-key violations: {result['foreign_key_violations']}")
        except (OSError, RuntimeError, ValueError) as exc:
            raise SystemExit(f"Backup verification failed: {exc}") from exc
    elif args.command == "restore":
        try:
            result = restore_backup(Path(args.file), database_path(), args.replace_existing)
            print(f"Database restored to: {result['restored_to']}")
            print(f"SHA-256: {result['source_sha256']}")
            if result['pre_restore_backup']:
                print(f"Previous database preserved at: {result['pre_restore_backup']}")
        except (OSError, RuntimeError, ValueError) as exc:
            raise SystemExit(f"Restore failed: {exc}") from exc


if __name__ == "__main__": main()
