"""Trains and who is aboard, in SQLite, so a restart loses nothing."""

from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from dataclasses import dataclass

OPEN, LAUNCHED, CANCELLED = "open", "launched", "cancelled"

SCHEMA = """
CREATE TABLE IF NOT EXISTS train (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id    TEXT    NOT NULL,
    message_id TEXT,
    issuer     TEXT    NOT NULL,
    place      TEXT    NOT NULL,
    launch_at  INTEGER NOT NULL,
    remind_at  INTEGER NOT NULL,
    reminded   INTEGER NOT NULL DEFAULT 0,
    status     TEXT    NOT NULL DEFAULT 'open',
    created_at INTEGER NOT NULL,
    menu       TEXT    NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS train_status ON train (status, launch_at);
CREATE TABLE IF NOT EXISTS passenger (
    train_id  INTEGER NOT NULL REFERENCES train(id) ON DELETE CASCADE,
    open_id   TEXT    NOT NULL,
    joined_at INTEGER NOT NULL,
    PRIMARY KEY (train_id, open_id)
);
CREATE TABLE IF NOT EXISTS setting (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


@dataclass(frozen=True)
class Train:
    id: int
    chat_id: str
    message_id: str | None
    issuer: str
    place: str
    launch_at: int
    remind_at: int
    reminded: bool
    status: str
    passengers: tuple[str, ...]
    menu: str = ""  # what the restaurant serves for this meal, shown on the card (may be empty)

    @property
    def is_open(self) -> bool:
        return self.status == OPEN


class Store:
    def __init__(self, path: str) -> None:
        self._lock = threading.RLock()
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA foreign_keys = ON")
        if path != ":memory:":
            self._db.execute("PRAGMA journal_mode = WAL")
        self._db.executescript(SCHEMA)
        columns = {row["name"] for row in self._db.execute("PRAGMA table_info(train)")}
        if "menu" not in columns:  # a database from before the menu was on the card
            self._db.execute("ALTER TABLE train ADD COLUMN menu TEXT NOT NULL DEFAULT ''")

    def close(self) -> None:
        with self._lock:
            self._db.close()

    @contextmanager
    def _tx(self):
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                yield self._db
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            else:
                self._db.execute("COMMIT")

    # ---- trains ----

    def create_train(
        self, chat_id: str, issuer: str, place: str, launch_at: int, remind_at: int, now: int, menu: str = ""
    ) -> Train:
        with self._tx() as db:
            cur = db.execute(
                "INSERT INTO train (chat_id, issuer, place, launch_at, remind_at, created_at, menu) VALUES (?,?,?,?,?,?,?)",
                (chat_id, issuer, place, launch_at, remind_at, now, menu),
            )
            train_id = cur.lastrowid
            db.execute("INSERT INTO passenger (train_id, open_id, joined_at) VALUES (?,?,?)", (train_id, issuer, now))
        return self.get(train_id)  # type: ignore[return-value]

    def get(self, train_id: int) -> Train | None:
        with self._lock:
            row = self._db.execute("SELECT * FROM train WHERE id = ?", (train_id,)).fetchone()
            if row is None:
                return None
            riders = self._db.execute(
                "SELECT open_id FROM passenger WHERE train_id = ? ORDER BY joined_at, rowid", (train_id,)
            ).fetchall()
        return self._train(row, tuple(r["open_id"] for r in riders))

    @staticmethod
    def _train(row: sqlite3.Row, passengers: tuple[str, ...]) -> Train:
        return Train(
            id=row["id"], chat_id=row["chat_id"], message_id=row["message_id"], issuer=row["issuer"],
            place=row["place"], launch_at=row["launch_at"], remind_at=row["remind_at"],
            reminded=bool(row["reminded"]), status=row["status"], passengers=passengers, menu=row["menu"],
        )

    def set_message_id(self, train_id: int, message_id: str) -> None:
        with self._tx() as db:
            db.execute("UPDATE train SET message_id = ? WHERE id = ?", (message_id, train_id))

    def set_status(self, train_id: int, status: str) -> None:
        with self._tx() as db:
            db.execute("UPDATE train SET status = ? WHERE id = ?", (status, train_id))

    def mark_reminded(self, train_id: int) -> None:
        with self._tx() as db:
            db.execute("UPDATE train SET reminded = 1 WHERE id = ?", (train_id,))

    def active_count(self, chat_id: str) -> int:
        with self._lock:
            return self._db.execute(
                "SELECT COUNT(*) FROM train WHERE chat_id = ? AND status = 'open'", (chat_id,)
            ).fetchone()[0]

    def _many(self, where: str, args: tuple) -> list[Train]:
        with self._lock:
            ids = [r["id"] for r in self._db.execute(f"SELECT id FROM train WHERE {where} ORDER BY launch_at, id", args)]
        return [t for t in (self.get(i) for i in ids) if t is not None]

    def due_reminders(self, now: int) -> list[Train]:
        """Open trains whose reminder time came but that have not left yet."""
        return self._many("status = 'open' AND reminded = 0 AND remind_at <= ? AND launch_at > ?", (now, now))

    def due_launches(self, now: int) -> list[Train]:
        return self._many("status = 'open' AND launch_at <= ?", (now,))

    def open_trains(self) -> list[Train]:
        return self._many("status = 'open'", ())

    def purge(self, before: int) -> int:
        """Forget finished trains older than `before` (epoch seconds)."""
        with self._tx() as db:
            return db.execute("DELETE FROM train WHERE status != 'open' AND launch_at < ?", (before,)).rowcount

    # ---- passengers ----

    def join(self, train_id: int, open_id: str, now: int) -> bool:
        """False when already aboard."""
        with self._tx() as db:
            cur = db.execute(
                "INSERT OR IGNORE INTO passenger (train_id, open_id, joined_at) VALUES (?,?,?)", (train_id, open_id, now)
            )
            return cur.rowcount == 1

    def leave(self, train_id: int, open_id: str) -> bool:
        """False when not aboard."""
        with self._tx() as db:
            return db.execute(
                "DELETE FROM passenger WHERE train_id = ? AND open_id = ?", (train_id, open_id)
            ).rowcount == 1

    # ---- settings ----

    def get_setting(self, key: str, default: str = "") -> str:
        with self._lock:
            row = self._db.execute("SELECT value FROM setting WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default

    def set_setting(self, key: str, value: str) -> None:
        with self._tx() as db:
            db.execute(
                "INSERT INTO setting (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )
