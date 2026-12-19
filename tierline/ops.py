"""Operations: audit log, error log and database backups.

Logs live in data/logs/: tierline.log (errors with tracebacks) and audit.jsonl (one
line per run, review and decision: who/what/when, never the document contents).

Back up the database (safe while the server is running):
    python -m tierline.ops backup            keeps the newest 14 copies in data/backups/
"""

from __future__ import annotations

import json
import logging
import sqlite3
import sys
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path

from .config import Settings, settings as default_settings

_loggers: dict[str, logging.Logger] = {}


def error_logger(cfg: Settings | None = None) -> logging.Logger:
    cfg = cfg or default_settings
    logdir = cfg.data_dir / "logs"
    key = str(logdir)
    if key not in _loggers:
        logdir.mkdir(parents=True, exist_ok=True)
        log = logging.getLogger(f"tierline.{len(_loggers)}")
        log.setLevel(logging.INFO)
        h = RotatingFileHandler(logdir / "tierline.log", maxBytes=2_000_000, backupCount=5, encoding="utf-8")
        h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        log.addHandler(h)
        log.propagate = False
        _loggers[key] = log
    return _loggers[key]


def audit(cfg: Settings | None, action: str, **fields) -> None:
    cfg = cfg or default_settings
    logdir = cfg.data_dir / "logs"
    try:
        logdir.mkdir(parents=True, exist_ok=True)
        line = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "action": action, **fields}
        with open(logdir / "audit.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(line, default=str) + "\n")
    except OSError:
        error_logger(cfg).exception("Could not write audit log")


def backup(cfg: Settings | None = None, keep: int = 14) -> Path:
    cfg = cfg or default_settings
    if not cfg.db_path.exists():
        raise FileNotFoundError(f"No database at {cfg.db_path}")
    dest_dir = cfg.data_dir / "backups"
    dest_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    dest = dest_dir / f"tierline-{stamp}.db"
    src = sqlite3.connect(cfg.db_path)
    dst = sqlite3.connect(dest)
    try:
        src.backup(dst)  # consistent copy even while the server is writing
    finally:
        dst.close()
        src.close()
    old = sorted(dest_dir.glob("tierline-*.db"))[:-keep] if keep > 0 else []
    for p in old:
        p.unlink(missing_ok=True)
    return dest


if __name__ == "__main__":
    if sys.argv[1:2] == ["backup"]:
        print(f"Backed up to {backup()}")
    else:
        print(__doc__)
