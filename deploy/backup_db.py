#!/usr/bin/env python3
"""Atomic online SQLite backup with integrity verification, gzip compression & retention.

Safe to run via cron while Octaviq is actively writing to WAL-mode SQLite databases.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import gzip
from pathlib import Path
import shutil
import sqlite3
import sys


def backup_sqlite_database(
    db_path: Path,
    backup_dir: Path,
    *,
    keep: int = 14,
    compress: bool = True,
) -> Path:
    """Create a consistent online snapshot of ``db_path`` and prune old backups."""
    src_path = Path(db_path).resolve()
    if not src_path.exists():
        raise FileNotFoundError(f"Database file not found: {src_path}")
    if src_path.stat().st_size == 0:
        raise ValueError(f"Database file is empty (0 bytes): {src_path}")

    out_dir = Path(backup_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    stem = src_path.stem
    tmp_db = out_dir / f".{stem}_{stamp}.tmp.db"
    final_path = out_dir / (f"{stem}_{stamp}.db.gz" if compress else f"{stem}_{stamp}.db")

    src_conn: sqlite3.Connection | None = None
    dst_conn: sqlite3.Connection | None = None
    try:
        src_conn = sqlite3.connect(f"file:{src_path}?mode=ro", uri=True, timeout=30.0)
        dst_conn = sqlite3.connect(str(tmp_db), timeout=30.0)
        src_conn.backup(dst_conn, pages=256, sleep=0.05)
        dst_conn.commit()
    finally:
        if dst_conn is not None:
            dst_conn.close()
        if src_conn is not None:
            src_conn.close()

    # Verify backup snapshot integrity before finalizing
    verify_conn = sqlite3.connect(str(tmp_db), timeout=15.0)
    try:
        row = verify_conn.execute("PRAGMA integrity_check;").fetchone()
        if not row or str(row[0]).lower() != "ok":
            raise RuntimeError(f"Backup integrity check failed: {row}")
    finally:
        verify_conn.close()

    if compress:
        tmp_gz = out_dir / f".{stem}_{stamp}.tmp.db.gz"
        with tmp_db.open("rb") as f_in, gzip.open(tmp_gz, "wb", compresslevel=6) as f_out:
            shutil.copyfileobj(f_in, f_out, length=1024 * 256)
        tmp_db.unlink(missing_ok=True)
        tmp_gz.replace(final_path)
    else:
        tmp_db.replace(final_path)

    prune_old_backups(out_dir, stem=stem, keep=max(1, int(keep)))
    return final_path


def prune_old_backups(backup_dir: Path, *, stem: str, keep: int) -> list[Path]:
    """Delete oldest backups beyond ``keep`` for the given database stem."""
    pattern_gz = sorted(backup_dir.glob(f"{stem}_*.db.gz"), key=lambda p: p.name, reverse=True)
    pattern_db = sorted(backup_dir.glob(f"{stem}_*.db"), key=lambda p: p.name, reverse=True)
    all_backups = sorted(pattern_gz + pattern_db, key=lambda p: p.name, reverse=True)
    removed: list[Path] = []
    for old in all_backups[max(1, keep) :]:
        try:
            old.unlink()
            removed.append(old)
        except OSError:
            pass
    return removed


def main(argv: list[str] | None = None) -> int:
    repo_root = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(description="Atomic online SQLite backup for Octaviq.")
    parser.add_argument(
        "--db",
        type=Path,
        default=repo_root / "data" / "trading_bot.db",
        help="Path to source SQLite database.",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=repo_root / "data" / "backups",
        help="Directory to store compressed backups.",
    )
    parser.add_argument("--keep", type=int, default=14, help="Number of recent backups to retain.")
    parser.add_argument("--no-compress", action="store_true", help="Store raw .db instead of .db.gz.")
    args = parser.parse_args(argv)

    try:
        out_file = backup_sqlite_database(
            args.db,
            args.out,
            keep=args.keep,
            compress=not args.no_compress,
        )
        size_kb = out_file.stat().st_size / 1024.0
        ts = datetime.now(timezone.utc).isoformat(timespec="seconds")
        print(f"[{ts}] OK backup={out_file} size_kb={size_kb:.1f} keep={args.keep}")
        return 0
    except Exception as exc:  # noqa: BLE001
        ts = datetime.now(timezone.utc).isoformat(timespec="seconds")
        print(f"[{ts}] ERROR backup_failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
