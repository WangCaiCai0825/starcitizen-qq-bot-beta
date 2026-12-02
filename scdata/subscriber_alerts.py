"""Collect official subscriber announcements and commit each notification with its delivery."""

import asyncio
import json
import logging
import re
import sqlite3
import time
from contextlib import closing
from dataclasses import asdict
from datetime import datetime, timedelta, timezone

from . import subscriber_promotions as promotions
from . import subscriber_testflights as flights
from .subscriber_cards import localize_subscriber_payload
from .sources.rsi_store import CommLink, PatchNote

log = logging.getLogger(__name__)
BEIJING = timezone(timedelta(hours=8))
WEEK = 7 * 86400
PREFIX = "RSI-SUBSCRIBER-1\n"
_monthly_lock = asyncio.Lock()


def _month_end(month):
    start = datetime.strptime(month, "%Y-%m").replace(tzinfo=BEIJING)
    return (start.replace(day=28) + timedelta(days=4)).replace(day=1).timestamp()


def _stage(db, source, entry, now):
    if source == "patches":
        if not flights.patch_candidate(entry) or not 0 <= now - entry.created < WEEK:
            return False
        kind, key, expires = "patch", str(entry.id), entry.created + WEEK
    else:
        month = promotions.promotion_month(entry)
        if month:
            earliest = datetime.fromtimestamp(now, BEIJING).strftime("%Y-%m")
            upcoming = datetime.fromtimestamp(_month_end(earliest), BEIJING).strftime("%Y-%m")
            if month not in (earliest, upcoming):
                return False
            kind, key, expires = "monthly", month, _month_end(month)
        elif flights.article_candidate(entry):
            kind, key, expires = "article", str(entry.id), now + 2 * WEEK
        else:
            return False
    fields = asdict(entry)
    if kind == "article":
        fields["observed_at"] = now
    result = db.execute("INSERT OR IGNORE INTO subscriber_sources VALUES (?,?,?,?,?)",
                        (kind, key, json.dumps(fields, ensure_ascii=False), 0, expires))
    return bool(result.rowcount)


def capture_feed(state, source, entries):
    """Use the news pages already downloaded, including pages recovered after downtime."""
    dedicated = set()
    now = time.time()
    with state._write() as db:
        for entry in entries:
            if not isinstance(entry, (CommLink, PatchNote)):
                continue
            _stage(db, source, entry, now)
            if source == "commlinks" and promotions.promotion_month(entry):
                dedicated.add(str(entry.id))
    return dedicated


def unpack(message):
    if message.startswith(PREFIX):
        return json.loads(message[len(PREFIX):])
    return None


def _expiry(payload):
    if payload["kind"] == "monthly":
        return _month_end(payload["month"])
    return payload.get("expires_at") or payload["published_at"] + WEEK


def expired(payload):
    return _expiry(payload) <= time.time()


def latest_month(state, month):
    with closing(sqlite3.connect(state.path, timeout=5)) as db:
        row = db.execute("SELECT payload FROM subscriber_latest WHERE month=?", (month,)).fetchone()
        return json.loads(row[0]) if row else None


async def monthly_payload(state, svc, article):
    month = promotions.promotion_month(article)
    async with _monthly_lock:
        cached = latest_month(state, month)
        if cached:
            return cached
        payload = await promotions.fetch_month(svc, article)
        if not payload or payload.get("month") != month:
            raise ValueError("官网正文未核实本月订阅奖励")
        payload = await localize_subscriber_payload(svc, payload)
        with state._write() as db:
            db.execute("INSERT INTO subscriber_latest VALUES (1,?,?) ON CONFLICT(singleton) DO UPDATE SET "
                       "month=excluded.month,payload=excluded.payload WHERE excluded.month>=subscriber_latest.month",
                       (month, json.dumps(payload, ensure_ascii=False)))
        return payload


def _finish(state, kind, key, payload, groups):
    now = time.time()
    with state._write() as db:
        if not db.execute("UPDATE subscriber_sources SET payload=NULL WHERE source=? AND item_id=? AND payload IS NOT NULL",
                          (kind, key)).rowcount:
            return 0
        if not payload or expired(payload):
            return 0
        if payload["kind"] == "trial":
            fresh = []
            for ship in payload["ships"]:
                name = re.sub(r"[^\w]", "", ship.casefold())
                if not name:
                    continue
                existing = db.execute("SELECT expires FROM subscriber_ships WHERE name=?", (name,)).fetchone()
                if existing and existing[0] > now:
                    continue
                db.execute("INSERT OR REPLACE INTO subscriber_ships VALUES (?,?)", (name, _expiry(payload)))
                fresh.append(ship)
            if not fresh:
                return 0
            payload = dict(payload, ships=fresh)
        elif payload.get("trials") and (end := payload.get("trial_expires_at")) and end > now:
            for ship in payload["trials"]:
                name = re.sub(r"[^\w]", "", ship.casefold())
                db.execute("INSERT INTO subscriber_ships VALUES (?,?) ON CONFLICT(name) DO UPDATE SET "
                           "expires=MAX(expires,excluded.expires)", (name, end))
        encoded = json.dumps(payload, ensure_ascii=False)
        state._enqueue(db, groups, [PREFIX + encoded])
        return 1


async def check(state, svc, groups):
    if not groups:
        return 0
    now = time.time()
    month = datetime.fromtimestamp(now, BEIJING).strftime("%Y-%m")
    # A durable discovery job makes the first run of the month work after a missed startup.
    with state._write() as db:
        db.execute("DELETE FROM subscriber_sources WHERE expires<=?", (now,))
        db.execute("DELETE FROM subscriber_ships WHERE expires<=?", (now,))
        checked = db.execute("SELECT month FROM subscriber_month WHERE singleton=1").fetchone()
        if not checked or checked[0] != month:
            db.execute("INSERT OR IGNORE INTO subscriber_sources VALUES ('discover',?,'{}',0,?)",
                       (month, _month_end(month)))
    with closing(sqlite3.connect(state.path, timeout=5)) as db:
        jobs = db.execute("SELECT source,item_id,payload FROM subscriber_sources WHERE payload IS NOT NULL AND retry_at<=? "
                          "ORDER BY CASE source WHEN 'monthly' THEN 0 WHEN 'discover' THEN 1 ELSE 2 END, rowid LIMIT 24",
                          (now,)).fetchall()
    count = 0
    for kind, key, raw in jobs:
        try:
            if kind == "discover":
                article = await promotions.discover_month(svc.client, key)
                with state._write() as db:
                    if article:
                        _stage(db, "commlinks", article, time.time())
                    db.execute("INSERT OR REPLACE INTO subscriber_month VALUES (1,?)", (key,))
                    db.execute("DELETE FROM subscriber_sources WHERE source='discover' AND item_id=?", (key,))
                continue
            fields = json.loads(raw)
            if kind == "monthly":
                payload = await monthly_payload(state, svc, CommLink(**fields))
            elif kind == "patch":
                payload = await flights.trial_from_patch(svc, PatchNote(**fields))
            else:
                observed_at = fields.pop("observed_at")
                payload = await flights.trial_from_article(svc, CommLink(**fields), observed_at=observed_at)
            if payload and kind != "monthly":
                payload = await localize_subscriber_payload(svc, payload)
            count += _finish(state, kind, key, payload, groups)
        except Exception as exc:
            with state._write() as db:
                db.execute("UPDATE subscriber_sources SET retry_at=? WHERE source=? AND item_id=? AND payload IS NOT NULL",
                           (time.time() + 600, kind, key))
            log.warning("RSI 订阅播报 %s %s 暂未完成，将重试 (%s): %.160s", kind, key, type(exc).__name__, exc)
    if count:
        log.info("RSI 订阅福利已加入群播报队列 %d 条", count)
    return count
