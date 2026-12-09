"""Small SQLite store for the bridge's own state: kill switch, position book, event log.

The position book is what the bridge believes it holds, built only from fills it
processed. ``reconcile`` compares it with the broker's view.
"""

from __future__ import annotations

import sqlite3
import threading
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Event:
    ts: str
    kind: str  # FILLED | REJECTED | KILL | RESUME | ERROR
    symbol: str
    action: str
    qty: int | None
    detail: str


class Store:
    def __init__(self, path: str | Path) -> None:
        p = Path(path)
        if str(p) != ":memory:":
            p.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(str(p), check_same_thread=False)
        self._db.executescript(
            """
            CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE IF NOT EXISTS book (symbol TEXT PRIMARY KEY, qty INTEGER);
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, kind TEXT, symbol TEXT,
                action TEXT, qty INTEGER, detail TEXT);
            """
        )

    # kill switch (persisted so a restart cannot silently re-enable trading)
    def is_killed(self) -> bool:
        with self._lock:
            row = self._db.execute("SELECT value FROM kv WHERE key='killed'").fetchone()
        return bool(row and row[0] == "1")

    def set_killed(self, killed: bool) -> None:
        with self._lock, self._db:
            self._db.execute(
                "INSERT INTO kv VALUES ('killed', ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                ("1" if killed else "0",),
            )

    # position book
    def net_position(self, symbol: str) -> int:
        with self._lock:
            row = self._db.execute("SELECT qty FROM book WHERE symbol=?", (symbol,)).fetchone()
        return int(row[0]) if row else 0

    def apply_fill(self, symbol: str, signed_qty: int) -> None:
        with self._lock, self._db:
            self._db.execute(
                "INSERT INTO book VALUES (?, ?) "
                "ON CONFLICT(symbol) DO UPDATE SET qty = qty + excluded.qty",
                (symbol, signed_qty),
            )

    def book(self) -> dict[str, int]:
        with self._lock:
            rows = self._db.execute("SELECT symbol, qty FROM book WHERE qty != 0").fetchall()
        return {s: int(q) for s, q in rows}

    # event log shown on the status page
    def add_event(
        self, ts: str, kind: str, symbol: str, action: str, qty: int | None, detail: str
    ) -> None:
        with self._lock, self._db:
            self._db.execute(
                "INSERT INTO events(ts, kind, symbol, action, qty, detail) VALUES (?,?,?,?,?,?)",
                (ts, kind, symbol, action, qty, detail),
            )

    def recent_events(self, limit: int = 20) -> list[Event]:
        with self._lock:
            rows = self._db.execute(
                "SELECT ts, kind, symbol, action, qty, detail FROM events ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [Event(*r) for r in rows]
