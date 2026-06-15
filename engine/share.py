"""
分享报告（隐金额）

设计：
- 用户在结果页点「分享」→ 生成 8 字符 token，存入 SQLite
- 访问 /share/{token} 返回静态 HTML 视图
- 所有具体金额（总资金 / 各仓位金额 / 手续费 / 现金）都被替换为 ***
- 保留：股票代码、名称、评分、权重 %、目标涨幅 %、点评等
- 自动清理 30 天前的记录
"""
from __future__ import annotations

import copy
import json
import logging
import secrets
import sqlite3
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional, Dict, Any, List

logger = logging.getLogger(__name__)

_DB_PATH = Path(__file__).resolve().parent.parent / ".cache" / "holdings.db"
_LOCK = threading.Lock()
_KEEP_DAYS = 30


def _get_conn() -> sqlite3.Connection:
    _DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(_DB_PATH), isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_db() -> None:
    with _LOCK, _get_conn() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS shared_reports (
                token      TEXT PRIMARY KEY,
                payload    TEXT NOT NULL,
                created_at REAL NOT NULL
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_share_created ON shared_reports(created_at)")


# ─────────────────────────────────────────────
# 隐金额（递归扫所有 dict / list，命中字段名就置 None）
# ─────────────────────────────────────────────
_REDACT_KEYS = {
    "total_capital",
    "target_amount", "actual_amount", "invested_amount",
    "commission", "transfer_fee", "total_cost", "stamp_duty",
    "total_invested", "total_fees", "remaining_cash",
    "marketValue", "market_value", "current_amount",
    "cost_price",          # 隐成本，避免别人按市场价倒算持仓
}


def _redact_recursive(obj: Any) -> Any:
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if k in _REDACT_KEYS:
                out[k] = None
            else:
                out[k] = _redact_recursive(v)
        return out
    if isinstance(obj, list):
        return [_redact_recursive(x) for x in obj]
    return obj


def redact_amounts(report: Dict[str, Any]) -> Dict[str, Any]:
    """递归隐去所有金额字段。"""
    return _redact_recursive(copy.deepcopy(report))


# ─────────────────────────────────────────────
# 分享 CRUD
# ─────────────────────────────────────────────
def create_share(report: Dict[str, Any]) -> str:
    """生成 8 字符 token 并存盘。返回 token。"""
    if not isinstance(report, dict) or not report:
        raise ValueError("报告内容不能为空")
    redacted = redact_amounts(report)
    token = secrets.token_urlsafe(6)[:8]   # ~8 字符 URL-safe
    now = time.time()
    with _LOCK, _get_conn() as conn:
        conn.execute(
            "INSERT INTO shared_reports(token, payload, created_at) VALUES (?,?,?)",
            (token, json.dumps(redacted, ensure_ascii=False), now),
        )
    cleanup_old()
    return token


def get_share(token: str) -> Optional[Dict[str, Any]]:
    with _LOCK, _get_conn() as conn:
        cur = conn.execute(
            "SELECT * FROM shared_reports WHERE token = ?", (token,)
        )
        row = cur.fetchone()
        if not row:
            return None
        return {
            "token":      row["token"],
            "payload":    json.loads(row["payload"]),
            "created_at": row["created_at"],
        }


def cleanup_old(keep_days: int = _KEEP_DAYS) -> int:
    cutoff = time.time() - keep_days * 86400
    with _LOCK, _get_conn() as conn:
        cur = conn.execute("DELETE FROM shared_reports WHERE created_at < ?", (cutoff,))
        return cur.rowcount


init_db()
