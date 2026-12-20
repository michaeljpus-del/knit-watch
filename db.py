"""SQLite：商品（去重/降价/结束提醒）、待发通知、平台封锁状态。"""
from __future__ import annotations

import json
import sqlite3
import threading

LOCK = threading.RLock()
from datetime import datetime

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    platform TEXT, id TEXT, cat TEXT, url TEXT, title TEXT, price INTEGER, buy_now INTEGER,
    verdict TEXT,            -- match / confirm / reject
    ev_json TEXT,            -- 评估结果（通知用）
    item_json TEXT,          -- 详情页缓存
    fetched_at TEXT, first_seen TEXT, end_time TEXT,
    closed INTEGER DEFAULT 0, notified INTEGER DEFAULT 0, notified_price INTEGER, ending_reminded INTEGER DEFAULT 0,
    PRIMARY KEY (platform, id)
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT, platform TEXT, item_id TEXT,
    kind TEXT,               -- new / drop / ending / alert
    instant INTEGER,         -- 1=即时提醒，0=进 22:00 日报
    payload TEXT, created_at TEXT, sent_at TEXT
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""


def iso(dt: datetime | None) -> str | None:
    return dt.isoformat(timespec="seconds") if dt else None


def parse_dt(s: str | None) -> datetime | None:
    return datetime.fromisoformat(s) if s else None


class DB:
    def __init__(self, path):
        self.conn = sqlite3.connect(str(path), check_same_thread=False)  # 四个平台并行写，用锁串行化
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)

    def q(self, sql: str, *args) -> list[sqlite3.Row]:
        with LOCK:  # 取结果也必须在锁里：结果是边读边取的，别的线程同时执行会读坏（曾导致 InterfaceError / 解码失败）
            cur = self.conn.execute(sql, args)
            rows = cur.fetchall()
            self.conn.commit()
        return rows

    def get(self, platform: str, id_: str):
        return next(iter(self.q("SELECT * FROM items WHERE platform=? AND id=?", platform, id_)), None)

    def upsert(self, row: dict) -> None:
        cols = list(row)
        self.q(f"INSERT INTO items ({','.join(cols)}) VALUES ({','.join('?' * len(cols))}) ON CONFLICT(platform,id) DO UPDATE SET "
               + ",".join(f"{c}=excluded.{c}" for c in cols if c not in ("platform", "id", "first_seen")), *row.values())

    def update(self, platform: str, id_: str, **f) -> None:
        self.q(f"UPDATE items SET {','.join(f'{k}=?' for k in f)} WHERE platform=? AND id=?", *f.values(), platform, id_)

    def ending_soon(self, now: datetime, hours: float):
        return self.q("SELECT * FROM items WHERE platform='yahoo_auction' AND closed=0 AND verdict='match' AND ending_reminded=0 "
                      "AND end_time > ? AND (julianday(end_time)-julianday(?))*24 <= ?", iso(now), iso(now), hours)

    def ending_before(self, now: datetime, until: datetime):
        return self.q("SELECT * FROM items WHERE platform='yahoo_auction' AND closed=0 AND verdict IN ('match','confirm') "
                      "AND end_time > ? AND end_time <= ? ORDER BY end_time", iso(now), iso(until))

    def close_ended(self, now: datetime) -> int:
        with LOCK:
            n = self.conn.execute("UPDATE items SET closed=1 WHERE closed=0 AND end_time IS NOT NULL AND end_time <= ?", (iso(now),)).rowcount
            self.conn.commit()
        return n

    def add_event(self, platform, item_id, kind: str, instant: bool, payload: dict, now: datetime) -> None:
        self.q("INSERT INTO events (platform,item_id,kind,instant,payload,created_at) VALUES (?,?,?,?,?,?)",
               platform, item_id, kind, int(instant), json.dumps(payload, ensure_ascii=False), iso(now))

    def pending(self, instant: bool):
        return self.q("SELECT * FROM events WHERE sent_at IS NULL AND instant=? ORDER BY id", int(instant))

    def mark_sent(self, ids: list[int], now: datetime) -> None:
        with LOCK:
            self.conn.executemany("UPDATE events SET sent_at=? WHERE id=?", [(iso(now), i) for i in ids])
            self.conn.commit()

    def sent_count(self, since: datetime, instant: bool) -> int:
        return len(self.q("SELECT 1 FROM events WHERE sent_at >= ? AND instant=? AND kind IN ('new','drop')", iso(since), int(instant)))

    def get_meta(self, key: str) -> str | None:
        r = self.q("SELECT value FROM meta WHERE key=?", key)
        return r[0]["value"] if r else None

    def set_meta(self, key: str, value: str) -> None:
        self.q("INSERT INTO meta VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", key, value)
