"""Production operations utilities: rotating/JSON logging and safe online SQLite backup."""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

_LOG = logging.getLogger(__name__)
_BACKUP_LOCK = threading.Lock()
_TG_BOT_TOKEN_PATH_RE = re.compile(r"(/bot)(\d+:[A-Za-z0-9_-]{8,})")
_API_SECRET_PATTERNS = (
    re.compile(r"\bAIza[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"\bgsk_[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\bsk-or-v1-[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\bsk-ant-[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b"),
)


def redact_secrets(text: str) -> str:
    """Scrub sensitive credential tokens from log strings."""
    out = _TG_BOT_TOKEN_PATH_RE.sub(r"\1<REDACTED>", str(text))
    for pat in _API_SECRET_PATTERNS:
        out = pat.sub("<REDACTED_KEY>", out)
    return out


class SecretRedactingFilter(logging.Filter):
    """Logging filter that strips Telegram bot tokens and similar secrets from log records."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact_secrets(record.msg)
        if record.args:
            if isinstance(record.args, tuple):
                record.args = tuple(redact_secrets(a) if isinstance(a, str) else a for a in record.args)
            elif isinstance(record.args, dict):
                record.args = {
                    k: (redact_secrets(v) if isinstance(v, str) else v) for k, v in record.args.items()
                }
        return True


class JsonLogFormatter(logging.Formatter):
    """Structured single-line JSON log formatter for production log aggregation."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def configure_production_logging(logs_dir: Path, json_format: bool = False, level: int = logging.INFO) -> Path:
    """Attach rotating file handler (10 MB x 5) and clean console/JSON formatter."""
    logs_dir.mkdir(parents=True, exist_ok=True)
    log_file = logs_dir / "octaviq.log"
    root = logging.getLogger()
    root.setLevel(level)

    formatter: logging.Formatter = (
        JsonLogFormatter()
        if json_format
        else logging.Formatter("%(asctime)s | %(levelname)-7s | %(name)s | %(message)s")
    )
    redact_filter = SecretRedactingFilter()

    # Silence noisy INFO HTTP client URL logs that may include bot token query/paths
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpx2").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)

    # Avoid duplicating handlers on reload/tests & keep formatters consistent
    resolved_log = log_file.resolve()
    matching_file_handlers = [
        h
        for h in root.handlers
        if isinstance(h, RotatingFileHandler)
        and Path(getattr(h, "baseFilename", "")).resolve() == resolved_log
    ]
    if not matching_file_handlers:
        fh = RotatingFileHandler(
            str(log_file),
            maxBytes=10 * 1024 * 1024,
            backupCount=5,
            encoding="utf-8",
        )
        fh.setFormatter(formatter)
        fh.addFilter(redact_filter)
        root.addHandler(fh)
    else:
        for h in matching_file_handlers:
            h.setFormatter(formatter)
            if not any(isinstance(f, SecretRedactingFilter) for f in h.filters):
                h.addFilter(redact_filter)

    console_handlers = [
        h
        for h in root.handlers
        if isinstance(h, logging.StreamHandler) and not isinstance(h, logging.FileHandler)
    ]
    if not console_handlers:
        sh = logging.StreamHandler()
        sh.setFormatter(formatter)
        sh.addFilter(redact_filter)
        root.addHandler(sh)
    else:
        for h in console_handlers:
            h.setFormatter(formatter)
            if not any(isinstance(f, SecretRedactingFilter) for f in h.filters):
                h.addFilter(redact_filter)

    return log_file


def backup_sqlite_database(db_path: Path, backups_dir: Path, keep_count: int = 7) -> dict[str, Any]:
    """Create a crash-consistent online hot backup of SQLite atomically under lock."""
    if not db_path.exists():
        raise FileNotFoundError(f"Database tidak ditemukan: {db_path}")

    with _BACKUP_LOCK:
        backups_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
        dest = backups_dir / f"trading_bot_{stamp}.db"
        tmp_dest = backups_dir / f".tmp_{os.getpid()}_{uuid.uuid4().hex[:8]}.db"

        src_conn: sqlite3.Connection | None = None
        dst_conn: sqlite3.Connection | None = None
        try:
            src_conn = sqlite3.connect(str(db_path), timeout=30.0)
            dst_conn = sqlite3.connect(str(tmp_dest))
            src_conn.backup(dst_conn)
        except Exception:
            if dst_conn is not None:
                dst_conn.close()
                dst_conn = None
            tmp_dest.unlink(missing_ok=True)
            raise
        finally:
            if dst_conn is not None:
                dst_conn.close()
            if src_conn is not None:
                src_conn.close()

        os.replace(tmp_dest, dest)

        # Retention pruning
        existing = sorted(backups_dir.glob("trading_bot_*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
        pruned = 0
        for stale in existing[max(1, int(keep_count)) :]:
            try:
                stale.unlink(missing_ok=True)
                pruned += 1
            except OSError as exc:
                _LOG.warning("Failed pruning stale SQLite backup %s: %s", stale, exc)

        size_bytes = dest.stat().st_size if dest.exists() else 0
        return {
            "filename": dest.name,
            "path": str(dest),
            "size_kb": round(size_bytes / 1024.0, 1),
            "created_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
            "pruned_old": pruned,
            "total_backups": len(list(backups_dir.glob("trading_bot_*.db"))),
        }


def list_backups(backups_dir: Path) -> list[dict[str, Any]]:
    if not backups_dir.exists():
        return []
    files = sorted(backups_dir.glob("trading_bot_*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
    return [
        {
            "filename": f.name,
            "size_kb": round(f.stat().st_size / 1024.0, 1),
            "created_at": datetime.fromtimestamp(f.stat().st_mtime, tz=timezone.utc)
            .replace(microsecond=0)
            .isoformat(),
        }
        for f in files
    ]
