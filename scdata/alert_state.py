"""Durable feed baselines and per-group delivery for official RSI announcements."""

import json
import re
import sqlite3
import time
import unicodedata
import uuid
from collections.abc import Callable, Iterable, Mapping
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path


_MOTD_HEADER = re.compile(
    r"message of the day|just now|(?:\d+|a|an|one)\s+(?:second|minute|hour|day|week|month|year)s? ago",
    re.IGNORECASE,
)


def _motd_lines(lines: Iterable[str]) -> list[str]:
    if isinstance(lines, str):
        lines = lines.splitlines()
    cleaned = (" ".join(unicodedata.normalize("NFC", line).split()) for line in lines)
    return list(dict.fromkeys(line for line in cleaned if line and not _MOTD_HEADER.fullmatch(line)))


def _motd_changes(row, lines: list[str]) -> list[str]:
    previous = set(json.loads(row[1]))
    return [line for line in lines if line not in previous]


@dataclass(frozen=True)
class Delivery:
    id: int
    group: int
    text: str
    token: str


class AlertState:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=5)) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS feeds (source TEXT PRIMARY KEY);
                CREATE TABLE IF NOT EXISTS seen (
                    source TEXT NOT NULL, item TEXT NOT NULL, PRIMARY KEY(source, item)
                );
                CREATE TABLE IF NOT EXISTS stores (
                    source TEXT PRIMARY KEY, confirmed TEXT NOT NULL, pending TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS motd_snapshots (
                    source TEXT PRIMARY KEY, revision REAL NOT NULL, lines TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS deliveries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    target INTEGER NOT NULL, text TEXT NOT NULL,
                    available_at REAL NOT NULL DEFAULT 0, token TEXT
                );
                CREATE INDEX IF NOT EXISTS delivery_order ON deliveries(target, id);
                CREATE TABLE IF NOT EXISTS group_pauses (target INTEGER PRIMARY KEY, until REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS submitted_for_review (
                    audit_id TEXT PRIMARY KEY, target INTEGER NOT NULL, text TEXT NOT NULL, submitted_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS subscriber_sources (
                    source TEXT NOT NULL, item_id TEXT NOT NULL, payload TEXT, retry_at REAL NOT NULL,
                    expires REAL NOT NULL, PRIMARY KEY(source,item_id)
                );
                CREATE TABLE IF NOT EXISTS subscriber_month (
                    singleton INTEGER PRIMARY KEY CHECK(singleton=1), month TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS subscriber_latest (
                    singleton INTEGER PRIMARY KEY CHECK(singleton=1), month TEXT NOT NULL, payload TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS subscriber_ships (name TEXT PRIMARY KEY, expires REAL NOT NULL);
            """)

    @contextmanager
    def _write(self):
        with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            yield db

    @staticmethod
    def _unseen(db, source: str, ids: Iterable[str]) -> list[str]:
        return [item for item in dict.fromkeys(ids) if not db.execute(
            "SELECT 1 FROM seen WHERE source=? AND item=?", (source, item)
        ).fetchone()]

    def unseen(self, source: str, ids: Iterable[str]) -> list[str]:
        """Skip expensive rendering on the first successful collection and on repeats."""
        with closing(sqlite3.connect(self.path, timeout=5)) as db:
            if not db.execute("SELECT 1 FROM feeds WHERE source=?", (source,)).fetchone():
                return []
            return self._unseen(db, source, ids)

    @staticmethod
    def _enqueue(db, groups: Iterable[int], messages: Iterable[str]) -> None:
        targets = tuple(dict.fromkeys(groups))
        db.executemany("INSERT INTO deliveries(target,text) VALUES (?,?)",
                       ((group, text) for text in messages if text.strip() for group in targets))

    def observe_feed(self, source: str, ids: Iterable[str], groups: Iterable[int],
                     messages: Mapping[str, str], *, handled: Iterable[str] = ()) -> int:
        """Persist a newest-first feed. An unrendered new item remains eligible for retry."""
        ids = list(dict.fromkeys(ids))
        if not ids:
            return 0
        with self._write() as db:
            if db.execute("INSERT OR IGNORE INTO feeds VALUES (?)", (source,)).rowcount:
                db.executemany("INSERT INTO seen VALUES (?,?)", ((source, item) for item in ids))
                return 0
            db.executemany("INSERT OR IGNORE INTO seen VALUES (?,?)", ((source, item) for item in handled))
            ready = [item for item in reversed(self._unseen(db, source, ids))
                     if messages.get(item, "").strip()]
            self._enqueue(db, groups, (messages[item] for item in ready))
            db.executemany("INSERT INTO seen VALUES (?,?)", ((source, item) for item in ready))
            return len(ready)

    def motd_revision(self, source: str) -> float | None:
        """Return the last committed revision so polling can replay newer snapshots in order."""
        with closing(sqlite3.connect(self.path, timeout=5)) as db:
            row = db.execute("SELECT revision FROM motd_snapshots WHERE source=?", (source,)).fetchone()
        return row[0] if row is not None else None

    def motd_changes(self, source: str, revision: float, lines: Iterable[str]) -> list[str]:
        """Preview new or rewritten paragraphs for rendering before acquiring a write lock."""
        with closing(sqlite3.connect(self.path, timeout=5)) as db:
            row = db.execute("SELECT revision,lines FROM motd_snapshots WHERE source=?", (source,)).fetchone()
        if row is None or revision <= row[0]:
            return []
        return _motd_changes(row, _motd_lines(lines))

    def observe_motd(self, source: str, revision: float, lines: Iterable[str], groups: Iterable[int],
                     message: str, *, expected_changes: Iterable[str]) -> int:
        """Commit the snapshot and its combined delivery together if the rendered diff is still current."""
        current = _motd_lines(lines)
        if not current:
            return 0
        with self._write() as db:
            row = db.execute("SELECT revision,lines FROM motd_snapshots WHERE source=?", (source,)).fetchone()
            if row is not None and revision <= row[0]:
                return 0
            changes = _motd_changes(row, current) if row is not None else []
            if changes:
                targets = tuple(groups)
                if changes != list(expected_changes) or not message.strip() or not targets:
                    return 0
                self._enqueue(db, targets, [message])
            db.execute(
                "INSERT INTO motd_snapshots(source,revision,lines) VALUES (?,?,?) "
                "ON CONFLICT(source) DO UPDATE SET revision=excluded.revision,lines=excluded.lines",
                (source, revision, json.dumps(current, ensure_ascii=False)),
            )
        return int(bool(changes))

    def observe_store(self, source: str, snapshot: dict[str, dict], groups: Iterable[int],
                      render_change: Callable[[dict, dict], str | list[str]]) -> int:
        """Accept a complete inventory. Each SKU must stabilize over two successful polls."""
        with self._write() as db:
            row = db.execute("SELECT confirmed,pending FROM stores WHERE source=?", (source,)).fetchone()
            if row is None:
                db.execute("INSERT INTO stores VALUES (?,?,?)", (source, json.dumps(snapshot), "{}"))
                return 0
            previous, pending = map(json.loads, row)
            confirmed = previous.copy()
            next_pending = {}
            for sku in previous.keys() | snapshot.keys():
                value = snapshot.get(sku)  # null represents absence in the pending map only.
                if previous.get(sku) == value:
                    continue
                if sku not in pending or pending[sku] != value:
                    next_pending[sku] = value
                elif value is None:
                    del confirmed[sku]
                else:
                    confirmed[sku] = value

            messages = []
            if confirmed != previous:
                rendered = render_change(previous, confirmed)
                messages = [rendered] if isinstance(rendered, str) else rendered
                self._enqueue(db, groups, messages)
            if confirmed != previous or next_pending != pending:
                db.execute("UPDATE stores SET confirmed=?, pending=? WHERE source=?",
                           (json.dumps(confirmed), json.dumps(next_pending), source))
            return sum(bool(text.strip()) for text in messages)

    def claim(self, group: int, *, lease_seconds: float = 600) -> Delivery | None:
        """Reserve its oldest eligible message, keeping one active delivery per group."""
        with self._write() as db:
            now = time.time()
            if db.execute("SELECT 1 FROM group_pauses WHERE target=? AND until>?", (group, now)).fetchone():
                return None
            if db.execute("SELECT 1 FROM deliveries WHERE target=? AND token IS NOT NULL AND available_at>?",
                          (group, now)).fetchone():
                return None
            row = db.execute("SELECT id,text FROM deliveries WHERE target=? AND available_at<=? ORDER BY id LIMIT 1",
                             (group, now)).fetchone()
            if row is None:
                return None
            delivery = Delivery(row[0], group, row[1], uuid.uuid4().hex)
            db.execute("UPDATE deliveries SET available_at=?,token=? WHERE id=?",
                       (now + lease_seconds, delivery.token, delivery.id))
            return delivery

    def ack(self, delivery: Delivery) -> bool:
        """Only the current holder can acknowledge a successful QQ delivery."""
        with self._write() as db:
            return bool(db.execute("DELETE FROM deliveries WHERE id=? AND token=?",
                                   (delivery.id, delivery.token)).rowcount)

    def record_audit(self, delivery: Delivery, audit_id: str) -> None:
        """QQ accepted the submission for moderation; keep its receipt without resubmitting."""
        with self._write() as db:
            if db.execute("DELETE FROM deliveries WHERE id=? AND token=?", (delivery.id, delivery.token)).rowcount:
                db.execute("INSERT OR IGNORE INTO submitted_for_review VALUES (?,?,?,?)",
                           (audit_id, delivery.group, delivery.text, time.time()))

    def retry(self, delivery: Delivery, delay_seconds: float = 60, *, group_wide: bool = True) -> bool:
        with self._write() as db:
            until = time.time() + delay_seconds
            updated = db.execute("UPDATE deliveries SET available_at=?, token=NULL WHERE id=? AND token=?",
                                 (until, delivery.id, delivery.token)).rowcount
            if updated and group_wide:
                db.execute("INSERT INTO group_pauses VALUES (?,?) ON CONFLICT(target) DO UPDATE SET until=MAX(until,excluded.until)",
                           (delivery.group, until))
            return bool(updated)
