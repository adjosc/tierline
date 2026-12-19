"""SQLite storage for packages and their reviews."""

from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime, timezone

from .config import Settings, settings as default_settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS packages (
    id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    part_number TEXT,
    customer TEXT,
    level INTEGER NOT NULL,
    status TEXT NOT NULL,          -- pending_review | approved | rejected
    review_json TEXT NOT NULL,
    reviewer_note TEXT,
    reviewed_at TEXT
);
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    module TEXT NOT NULL,
    status TEXT NOT NULL,          -- pending_review | approved | rejected
    input_json TEXT NOT NULL,
    result_json TEXT NOT NULL,
    reviewer_note TEXT,
    reviewed_at TEXT
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, cfg: Settings | None = None):
        self.cfg = cfg or default_settings
        self.cfg.data_dir.mkdir(parents=True, exist_ok=True)
        self.cfg.packages_dir.mkdir(parents=True, exist_ok=True)
        with self._conn() as c:
            c.executescript(SCHEMA)

    @contextmanager
    def _conn(self):
        conn = sqlite3.connect(self.cfg.db_path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def new_id(self) -> str:
        return uuid.uuid4().hex[:12]

    def save(self, pkg_id: str, review, level: int, customer: str | None) -> None:
        with self._conn() as c:
            c.execute(
                "INSERT INTO packages (id, created_at, part_number, customer, level, status, review_json) "
                "VALUES (?, ?, ?, ?, ?, 'pending_review', ?)",
                (pkg_id, _now(), review.identity.get("part_number"), customer, level, json.dumps(asdict(review))),
            )

    def list(self) -> list[dict]:
        with self._conn() as c:
            rows = c.execute("SELECT * FROM packages ORDER BY created_at DESC").fetchall()
        out = []
        for r in rows:
            rev = json.loads(r["review_json"])
            out.append({"id": r["id"], "created_at": r["created_at"], "part_number": r["part_number"],
                        "customer": r["customer"], "level": r["level"], "status": r["status"],
                        "counts": rev.get("counts", {})})
        return out

    def get(self, pkg_id: str) -> dict | None:
        with self._conn() as c:
            r = c.execute("SELECT * FROM packages WHERE id = ?", (pkg_id,)).fetchone()
        if not r:
            return None
        d = dict(r)
        d["review"] = json.loads(d.pop("review_json"))
        return d

    def set_decision(self, pkg_id: str, status: str, note: str) -> bool:
        with self._conn() as c:
            cur = c.execute(
                "UPDATE packages SET status = ?, reviewer_note = ?, reviewed_at = ? WHERE id = ?",
                (status, note, _now(), pkg_id),
            )
            return cur.rowcount == 1

    # ------------------------------------------------------------ module runs

    def save_run(self, run_id: str, module: str, data: dict, result: dict) -> None:
        with self._conn() as c:
            c.execute(
                "INSERT INTO runs (id, created_at, module, status, input_json, result_json) "
                "VALUES (?, ?, ?, 'pending_review', ?, ?)",
                (run_id, _now(), module, json.dumps(data), json.dumps(result)),
            )

    def list_runs(self, module: str | None = None) -> list[dict]:
        q, args = "SELECT id, created_at, module, status, result_json FROM runs", ()
        if module:
            q, args = q + " WHERE module = ?", (module,)
        with self._conn() as c:
            rows = c.execute(q + " ORDER BY created_at DESC", args).fetchall()
        return [{"id": r["id"], "created_at": r["created_at"], "module": r["module"], "status": r["status"],
                 "counts": json.loads(r["result_json"]).get("counts", {})} for r in rows]

    def get_run(self, run_id: str) -> dict | None:
        with self._conn() as c:
            r = c.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        if not r:
            return None
        d = dict(r)
        d["input"] = json.loads(d.pop("input_json"))
        d["result"] = json.loads(d.pop("result_json"))
        return d

    def set_run_decision(self, run_id: str, status: str, note: str) -> bool:
        with self._conn() as c:
            cur = c.execute("UPDATE runs SET status = ?, reviewer_note = ?, reviewed_at = ? WHERE id = ?",
                            (status, note, _now(), run_id))
            return cur.rowcount == 1
