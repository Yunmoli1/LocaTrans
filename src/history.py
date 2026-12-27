"""翻译历史：本地 SQLite 存储（data/history.db），完全离线、不外发任何数据。

相同语言对 + 相同源文只保留一条记录：重复翻译会原地更新（时间/译文/状态
刷新为最新），不再堆积重复条目。旧版本数据库在首次连接时自动迁移合并。
"""
from __future__ import annotations

import hashlib
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from paths import app_root

ROOT = app_root()
DB_PATH = ROOT / "data" / "history.db"


def _hash(direction: str, source: str) -> str:
    return hashlib.sha256(f"{direction}\n{source}".encode("utf-8")).hexdigest()


def _conn() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH)
    _ensure_schema(con)
    return con


def _ensure_schema(con: sqlite3.Connection) -> None:
    con.execute(
        """CREATE TABLE IF NOT EXISTS records (
               id       INTEGER PRIMARY KEY AUTOINCREMENT,
               created  TEXT NOT NULL,
               direction TEXT NOT NULL,
               source   TEXT NOT NULL,
               target   TEXT NOT NULL,
               segments INTEGER NOT NULL,
               elapsed  REAL NOT NULL,
               status   TEXT NOT NULL,
               hash     TEXT
           )"""
    )
    cols = {row[1] for row in con.execute("PRAGMA table_info(records)")}
    if "hash" not in cols:  # 旧版表结构：补 hash 列并回填
        con.execute("ALTER TABLE records ADD COLUMN hash TEXT")
        rows = con.execute(
            "SELECT id, direction, source FROM records WHERE hash IS NULL"
        ).fetchall()
        for rid, direction, source in rows:
            con.execute(
                "UPDATE records SET hash = ? WHERE id = ?",
                (_hash(direction, source), rid),
            )
        # 旧版可能积累过完全重复的记录：同一指纹仅保留最新一条
        con.execute(
            "DELETE FROM records WHERE id NOT IN"
            " (SELECT MAX(id) FROM records GROUP BY hash)"
        )
    con.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_records_hash ON records(hash)")
    con.commit()


def add(
    *,
    direction: str,
    source: str,
    target: str,
    segments: int,
    elapsed: float,
    status: str,
) -> int:
    """写入一条记录；源文+语言对相同则原地更新，返回记录 id。"""
    created = time.strftime("%Y-%m-%d %H:%M:%S")
    h = _hash(direction, source)
    with closing(_conn()) as con:
        con.execute(
            """INSERT INTO records (created, direction, source, target, segments,
                                    elapsed, status, hash)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(hash) DO UPDATE SET
                   created  = excluded.created,
                   target   = excluded.target,
                   segments = excluded.segments,
                   elapsed  = excluded.elapsed,
                   status   = excluded.status""",
            (created, direction, source, target, segments, elapsed, status, h),
        )
        con.commit()
        row = con.execute("SELECT id FROM records WHERE hash = ?", (h,)).fetchone()
        return int(row[0])


def search(query: str = "", limit: int = 300) -> list[dict]:
    """按时间倒序列出记录；query 非空时对源文/译文做模糊搜索。"""
    with closing(_conn()) as con:
        con.row_factory = sqlite3.Row
        q = query.strip()
        if q:
            like = f"%{q}%"
            cur = con.execute(
                "SELECT * FROM records WHERE source LIKE ? OR target LIKE ?"
                " ORDER BY created DESC, id DESC LIMIT ?",
                (like, like, limit),
            )
        else:
            cur = con.execute(
                "SELECT * FROM records ORDER BY created DESC, id DESC LIMIT ?",
                (limit,),
            )
        return [dict(r) for r in cur.fetchall()]


def get(record_id: int) -> dict | None:
    with closing(_conn()) as con:
        con.row_factory = sqlite3.Row
        cur = con.execute("SELECT * FROM records WHERE id = ?", (record_id,))
        row = cur.fetchone()
        return dict(row) if row else None


def delete(record_id: int) -> None:
    with closing(_conn()) as con:
        con.execute("DELETE FROM records WHERE id = ?", (record_id,))
        con.commit()


def clear_all() -> None:
    with closing(_conn()) as con:
        con.execute("DELETE FROM records")
        con.commit()
