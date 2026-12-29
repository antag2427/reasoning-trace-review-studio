"""SQLite online backup, verification and safe restore helpers."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from app.config import get_settings


def database_path() -> Path:
    settings = get_settings()
    if not settings.database_url.startswith("sqlite"):
        raise RuntimeError("The built-in backup commands currently support SQLite databases only.")
    from sqlalchemy.engine import make_url
    parsed = make_url(settings.database_url)
    if not parsed.database or parsed.database == ":memory:":
        raise RuntimeError("A file-backed SQLite database is required for backup and restore.")
    return Path(parsed.database).expanduser().resolve()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _validate_sqlite(path: Path) -> tuple[str, list[tuple]]:
    if not path.is_file():
        raise FileNotFoundError(f"Database file does not exist: {path}")
    connection = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=15)
    try:
        integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
        foreign_keys = connection.execute("PRAGMA foreign_key_check").fetchall()
        if integrity != "ok":
            raise RuntimeError(f"SQLite integrity check failed: {integrity}")
        if foreign_keys:
            raise RuntimeError(f"SQLite foreign-key check failed with {len(foreign_keys)} violation(s).")
        return integrity, foreign_keys
    finally:
        connection.close()


def _manifest_path(path: Path) -> Path:
    return path.with_suffix(path.suffix + ".manifest.json")


def create_backup(source: Path, output: Path, overwrite: bool = False) -> dict:
    source, output = source.expanduser().resolve(), output.expanduser().resolve()
    if source == output:
        raise ValueError("Backup output must be different from the live database path.")
    if not source.is_file():
        raise FileNotFoundError(f"Live database file does not exist: {source}")
    if output.exists() and not overwrite:
        raise FileExistsError(f"Backup already exists: {output}; pass --overwrite to replace it.")
    output.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{output.name}.", suffix=".tmp", dir=output.parent)
    os.close(fd)
    temp_path = Path(temp_name)
    try:
        with closing(sqlite3.connect(source, timeout=30)) as src, closing(sqlite3.connect(temp_path, timeout=30)) as dst:
            src.backup(dst, pages=256, sleep=0.05)
        os.chmod(temp_path, 0o600)
        integrity, foreign_keys = _validate_sqlite(temp_path)
        digest = _sha256(temp_path)
        with closing(sqlite3.connect(temp_path)) as check_db:
            try:
                schema_revision = check_db.execute("SELECT version_num FROM alembic_version").fetchone()
            except sqlite3.OperationalError:
                schema_revision = None
        manifest = {
            "backup_format_version": 1,
            "created_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            "application_version": get_settings().app_version,
            "sha256": digest,
            "size_bytes": temp_path.stat().st_size,
            "sqlite_integrity": integrity,
            "foreign_key_violations": len(foreign_keys),
            "schema_revision": schema_revision[0] if schema_revision else None,
        }
        os.replace(temp_path, output)
        manifest_path = _manifest_path(output)
        fd, manifest_temp_name = tempfile.mkstemp(prefix=f".{manifest_path.name}.", suffix=".tmp", dir=output.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(manifest, handle, ensure_ascii=False, indent=2)
                handle.write("\n")
            os.chmod(manifest_temp_name, 0o600)
            os.replace(manifest_temp_name, manifest_path)
        except Exception:
            try: os.unlink(manifest_temp_name)
            except FileNotFoundError: pass
            raise
        return manifest
    finally:
        try: temp_path.unlink()
        except FileNotFoundError: pass


def verify_backup(path: Path, require_manifest: bool = False) -> dict:
    path = path.expanduser().resolve()
    integrity, foreign_keys = _validate_sqlite(path)
    digest = _sha256(path)
    sidecar = _manifest_path(path)
    manifest = None
    if sidecar.exists():
        try:
            manifest = json.loads(sidecar.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RuntimeError("Backup manifest is unreadable.") from exc
        if not isinstance(manifest, dict) or manifest.get("backup_format_version") != 1:
            raise RuntimeError("Backup manifest version or structure is unsupported.")
        if manifest.get("sha256") != digest or manifest.get("size_bytes") != path.stat().st_size:
            raise RuntimeError("Backup checksum or size does not match its manifest.")
    elif require_manifest:
        raise RuntimeError("Backup manifest is required but missing.")
    return {"path": str(path), "sha256": digest, "size_bytes": path.stat().st_size,
            "sqlite_integrity": integrity, "foreign_key_violations": len(foreign_keys),
            "manifest_present": manifest is not None, "manifest": manifest}


def restore_backup(source: Path, target: Path, replace_existing: bool = False) -> dict:
    source, target = source.expanduser().resolve(), target.expanduser().resolve()
    if source == target:
        raise ValueError("Restore source and target must be different files.")
    verify_backup(source)
    if target.exists() and not replace_existing:
        raise FileExistsError(f"Restore target already exists: {target}; pass --replace-existing to replace it.")
    target.parent.mkdir(parents=True, exist_ok=True)
    pre_restore_backup = None
    if target.exists():
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        pre_restore_backup = target.with_name(f"{target.name}.pre-restore-{stamp}.sqlite")
        create_backup(target, pre_restore_backup, overwrite=False)
    fd, temp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".restore", dir=target.parent)
    os.close(fd)
    temp_path = Path(temp_name)
    try:
        with closing(sqlite3.connect(source, timeout=30)) as src, closing(sqlite3.connect(temp_path, timeout=30)) as dst:
            src.backup(dst, pages=256, sleep=0.05)
        os.chmod(temp_path, 0o600)
        _validate_sqlite(temp_path)
        if target.exists():
            for suffix in ("-wal", "-shm"):
                side_file = Path(str(target) + suffix)
                if side_file.exists():
                    side_file.unlink()
        os.replace(temp_path, target)
        source_manifest = _manifest_path(source)
        if source_manifest.exists():
            shutil.copy2(source_manifest, _manifest_path(target))
        else:
            try: _manifest_path(target).unlink()
            except FileNotFoundError: pass
        return {"restored_to": str(target), "source_sha256": _sha256(target),
                "pre_restore_backup": str(pre_restore_backup) if pre_restore_backup else None}
    finally:
        try: temp_path.unlink()
        except FileNotFoundError: pass
