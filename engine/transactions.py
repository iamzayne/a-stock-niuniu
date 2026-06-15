"""
交易流水表 — 持仓的「原始事实」，holdings 表是它的衍生快照。

- 数据库：复用 `.cache/holdings.db`
- buy / sell 时自动写一条流水（不破坏现有 holdings 写入逻辑）
- 「从流水重算成本」会按时间序列重放，覆盖 holdings 的 cost_price / shares / realized_pnl

表结构：
    transactions(id, code, action, price, shares, fee, notes,
                 trade_date YYYY-MM-DD, created_at)
"""
from __future__ import annotations

import sqlite3
import threading
import time
from datetime import date as _date
from pathlib import Path
from typing import List, Dict, Any, Optional

_DB_PATH = Path(__file__).resolve().parent.parent / ".cache" / "holdings.db"
_DB_LOCK = threading.Lock()

BUY = "buy"
SELL = "sell"
_VALID_ACTIONS = {BUY, SELL}


def _get_conn() -> sqlite3.Connection:
    _DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(_DB_PATH), isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_db() -> None:
    with _DB_LOCK, _get_conn() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS transactions (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                code        TEXT NOT NULL,
                action      TEXT NOT NULL CHECK(action IN ('buy','sell')),
                price       REAL NOT NULL,
                shares      INTEGER NOT NULL,
                fee         REAL DEFAULT 0,
                notes       TEXT,
                trade_date  TEXT NOT NULL,
                created_at  REAL NOT NULL
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_transactions_code ON transactions(code)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_transactions_date ON transactions(trade_date)")


def _row_to_dict(row: sqlite3.Row) -> Dict[str, Any]:
    return {k: row[k] for k in row.keys()}


def _today() -> str:
    return _date.today().isoformat()


def record(code: str, action: str, price: float, shares: int,
           fee: float = 0.0, notes: Optional[str] = None,
           trade_date: Optional[str] = None) -> Dict[str, Any]:
    """插入一笔交易流水。trade_date 留空则用今天。"""
    code = (code or "").strip()
    if not code:
        raise ValueError("股票代码不能为空")
    if action not in _VALID_ACTIONS:
        raise ValueError(f"action 必须是 {_VALID_ACTIONS}")
    if price <= 0 or shares <= 0:
        raise ValueError("价格和股数必须大于 0")
    trade_date = (trade_date or "").strip() or _today()

    with _DB_LOCK, _get_conn() as conn:
        cur = conn.execute("""
            INSERT INTO transactions(code, action, price, shares, fee, notes, trade_date, created_at)
            VALUES (?,?,?,?,?,?,?,?)
            RETURNING *
        """, (code, action, price, shares, fee or 0.0, notes, trade_date, time.time()))
        return _row_to_dict(cur.fetchone())


def list_for(code: str) -> List[Dict[str, Any]]:
    """按时间正序返回某 code 的所有流水（trade_date ASC, id ASC）。"""
    code = (code or "").strip()
    if not code:
        return []
    with _DB_LOCK, _get_conn() as conn:
        cur = conn.execute("""
            SELECT * FROM transactions
             WHERE code = ?
             ORDER BY trade_date ASC, id ASC
        """, (code,))
        return [_row_to_dict(r) for r in cur.fetchall()]


def remove(tx_id: int) -> bool:
    with _DB_LOCK, _get_conn() as conn:
        cur = conn.execute("DELETE FROM transactions WHERE id = ?", (tx_id,))
        return cur.rowcount > 0


def replay(code: str) -> Dict[str, Any]:
    """
    按时间顺序重放该 code 全部流水，得到当前状态：
      cost_price / shares / realized_pnl
    采用加权平均成本（与现有 holdings.buy 语义一致）。

    返回：{cost_price, shares, realized_pnl, tx_count}
    若流水为空：返回 shares=0 的初始态。
    """
    txs = list_for(code)
    cost = 0.0
    shares = 0
    realized = 0.0

    for tx in txs:
        a = tx["action"]
        p = tx["price"] or 0.0
        q = tx["shares"] or 0
        if a == BUY:
            total_cost = cost * shares + p * q
            shares += q
            cost = total_cost / shares if shares > 0 else 0.0
        elif a == SELL:
            sellable = min(q, shares)
            if sellable > 0:
                realized += (p - cost) * sellable
                shares -= sellable
                if shares == 0:
                    cost = 0.0

    return {
        "cost_price": round(cost, 4) if shares > 0 else None,
        "shares": shares,
        "realized_pnl": round(realized, 4),
        "tx_count": len(txs),
    }


# 模块加载时确保表存在
init_db()
