"""
复盘历史快照存储（SQLite）。

设计原则：
- 与 holdings 共用同一个 db 文件 `.cache/holdings.db`，但是独立的表
- 每天**最多写一次**完整快照（dashboards.date PK）
- 写入时机：用户访问当日复盘 + 当日数据已定终（>= 17:30）+ 数据库尚无当日记录
- 历史范围：最近 30 天（自动清理更老的）

表结构：
    dashboards(
        date PRIMARY KEY,        -- "YYYY-MM-DD"
        payload TEXT NOT NULL,   -- JSON: 大盘 / 板块 / 龙虎榜 / 情绪 / 我的异动
        ai_summary TEXT,         -- AI 一句话总结（可选，可独立更新）
        created_at REAL NOT NULL,
        updated_at REAL NOT NULL
    )
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional, List, Dict, Any

_DB_PATH = Path(__file__).resolve().parent.parent / ".cache" / "holdings.db"
_DB_LOCK = threading.Lock()
_HISTORY_KEEP_DAYS = 30


def _get_conn() -> sqlite3.Connection:
    _DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(_DB_PATH), isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_db() -> None:
    with _DB_LOCK, _get_conn() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS dashboards (
                date       TEXT PRIMARY KEY,
                payload    TEXT NOT NULL,
                ai_summary TEXT,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_dashboards_date ON dashboards(date DESC)")


def get(date: str) -> Optional[Dict[str, Any]]:
    """读某日复盘。payload 已自动 JSON 解码。"""
    with _DB_LOCK, _get_conn() as conn:
        cur = conn.execute("SELECT * FROM dashboards WHERE date = ?", (date,))
        row = cur.fetchone()
        if not row:
            return None
        return {
            "date": row["date"],
            "payload": json.loads(row["payload"]) if row["payload"] else {},
            "ai_summary": row["ai_summary"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }


def upsert(date: str, payload: Dict[str, Any],
           ai_summary: Optional[str] = None) -> None:
    """落盘当日复盘。ai_summary 为 None 时保留原值（可独立更新）。"""
    now = time.time()
    pj = json.dumps(payload, ensure_ascii=False)
    with _DB_LOCK, _get_conn() as conn:
        conn.execute("""
            INSERT INTO dashboards(date, payload, ai_summary, created_at, updated_at)
            VALUES (?,?,?,?,?)
            ON CONFLICT(date) DO UPDATE SET
                payload    = excluded.payload,
                ai_summary = COALESCE(excluded.ai_summary, ai_summary),
                updated_at = excluded.updated_at
        """, (date, pj, ai_summary, now, now))


def set_ai_summary(date: str, summary: str) -> bool:
    """独立更新 AI 总结字段。返回是否影响到记录。"""
    with _DB_LOCK, _get_conn() as conn:
        cur = conn.execute(
            "UPDATE dashboards SET ai_summary = ?, updated_at = ? WHERE date = ?",
            (summary, time.time(), date),
        )
        return cur.rowcount > 0


def list_dates(limit: int = _HISTORY_KEEP_DAYS) -> List[str]:
    """返回有快照的日期列表，最新在前。"""
    with _DB_LOCK, _get_conn() as conn:
        cur = conn.execute(
            "SELECT date FROM dashboards ORDER BY date DESC LIMIT ?",
            (limit,),
        )
        return [r["date"] for r in cur.fetchall()]


def cleanup_old(keep_days: int = _HISTORY_KEEP_DAYS) -> int:
    """清理超过 keep_days 天的历史快照。返回删除行数。"""
    cutoff = (datetime.now() - timedelta(days=keep_days)).strftime("%Y-%m-%d")
    with _DB_LOCK, _get_conn() as conn:
        cur = conn.execute("DELETE FROM dashboards WHERE date < ?", (cutoff,))
        return cur.rowcount


# 模块加载时确保表存在
init_db()
