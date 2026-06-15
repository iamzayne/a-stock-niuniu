"""
持仓 / 自选股的本地 SQLite 存储层。

- 数据库文件：`.cache/holdings.db`（与其他缓存同目录）
- 完全本地，无任何外部依赖，stdlib 即可
- 同一代码下 `watchlist` / `portfolio` 互相独立（一只股可同时在两个池子）

表结构：
    holdings(
        id, code, type, cost_price, shares,
        notes, sell_conditions, target_price, target_pct,
        added_at, updated_at
    )
"""
from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path
from typing import List, Dict, Any, Optional

_DB_PATH = Path(__file__).resolve().parent.parent / ".cache" / "holdings.db"
_DB_LOCK = threading.Lock()

WATCHLIST = "watchlist"
PORTFOLIO = "portfolio"
_VALID_TYPES = {WATCHLIST, PORTFOLIO}


def _get_conn() -> sqlite3.Connection:
    _DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(_DB_PATH), isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def _ensure_column(conn, table: str, col: str, type_: str) -> None:
    """轻量「迁移」：列不存在就 ADD COLUMN。SQLite 不支持 IF NOT EXISTS。"""
    cur = conn.execute(f"PRAGMA table_info({table})")
    cols = {row["name"] for row in cur.fetchall()}
    if col not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {type_}")


def init_db() -> None:
    with _DB_LOCK, _get_conn() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS holdings (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                code            TEXT NOT NULL,
                type            TEXT NOT NULL CHECK(type IN ('watchlist','portfolio')),
                cost_price      REAL,
                shares          INTEGER,
                notes           TEXT,
                sell_conditions TEXT,
                target_price    REAL,
                target_pct      REAL,
                added_at        REAL NOT NULL,
                updated_at      REAL NOT NULL,
                UNIQUE(code, type)
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_holdings_type ON holdings(type)")
        # 迁移：板块字段（首次启动 / 老库自动补）
        _ensure_column(conn, "holdings", "industry", "TEXT")
        # 迁移：股票名称（最低周更，存了不再每次拉）
        _ensure_column(conn, "holdings", "name", "TEXT")
        # 迁移：已实现盈亏 — 部分卖出时累加，避免显示的"累计盈亏"随股数减少而缩水
        _ensure_column(conn, "holdings", "realized_pnl", "REAL DEFAULT 0")


def _row_to_dict(row: sqlite3.Row) -> Dict[str, Any]:
    return {k: row[k] for k in row.keys()}


def _upsert(conn, code: str, type_: str,
            cost_price=None, shares=None, notes=None,
            sell_conditions=None, target_price=None, target_pct=None):
    """单纯的 upsert 实现，复用给 add() 和自动镜像逻辑。"""
    now = time.time()
    cur = conn.execute("""
        INSERT INTO holdings(
            code, type, cost_price, shares, notes,
            sell_conditions, target_price, target_pct,
            added_at, updated_at
        ) VALUES (?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(code, type) DO UPDATE SET
            cost_price = COALESCE(excluded.cost_price, cost_price),
            shares = COALESCE(excluded.shares, shares),
            notes = COALESCE(excluded.notes, notes),
            sell_conditions = COALESCE(excluded.sell_conditions, sell_conditions),
            target_price = COALESCE(excluded.target_price, target_price),
            target_pct = COALESCE(excluded.target_pct, target_pct),
            updated_at = excluded.updated_at
        RETURNING *
    """, (code, type_, cost_price, shares, notes,
          sell_conditions, target_price, target_pct, now, now))
    return cur.fetchone()


def add(code: str, type_: str,
        cost_price: Optional[float] = None,
        shares: Optional[int] = None,
        notes: Optional[str] = None,
        sell_conditions: Optional[str] = None,
        target_price: Optional[float] = None,
        target_pct: Optional[float] = None) -> Dict[str, Any]:
    code = code.strip()
    if not code:
        raise ValueError("股票代码不能为空")
    if type_ not in _VALID_TYPES:
        raise ValueError(f"type 必须是 {_VALID_TYPES}")
    if type_ == PORTFOLIO and (cost_price is None or shares is None):
        raise ValueError("持仓必须填成本价和股数")

    with _DB_LOCK, _get_conn() as conn:
        row = _upsert(conn, code, type_, cost_price, shares, notes,
                      sell_conditions, target_price, target_pct)

        # 自动镜像：添加 portfolio 时确保 watchlist 也有记录
        # （持仓必然是自选的子集；卖完后 watchlist 还在，看好理由不丢）
        if type_ == PORTFOLIO:
            _upsert(conn, code, WATCHLIST,
                    notes=notes,
                    sell_conditions=sell_conditions,
                    target_price=target_price,
                    target_pct=target_pct)

        return _row_to_dict(row)


def update(item_id: int, **fields) -> Optional[Dict[str, Any]]:
    allowed = {"cost_price", "shares", "notes", "sell_conditions",
               "target_price", "target_pct"}
    sets = {k: v for k, v in fields.items() if k in allowed}
    if not sets:
        return get(item_id)

    sets["updated_at"] = time.time()
    cols = ", ".join(f"{k} = ?" for k in sets)
    vals = list(sets.values()) + [item_id]

    with _DB_LOCK, _get_conn() as conn:
        cur = conn.execute(
            f"UPDATE holdings SET {cols} WHERE id = ? RETURNING *", vals)
        row = cur.fetchone()
        return _row_to_dict(row) if row else None


def remove(item_id: int) -> bool:
    with _DB_LOCK, _get_conn() as conn:
        cur = conn.execute("DELETE FROM holdings WHERE id = ?", (item_id,))
        return cur.rowcount > 0


def get(item_id: int) -> Optional[Dict[str, Any]]:
    with _DB_LOCK, _get_conn() as conn:
        cur = conn.execute("SELECT * FROM holdings WHERE id = ?", (item_id,))
        row = cur.fetchone()
        return _row_to_dict(row) if row else None


def list_all(type_: Optional[str] = None) -> List[Dict[str, Any]]:
    """
    返回 holdings 记录。
    - portfolio：自动过滤 shares=0 的"幽灵记录"（清仓但保留 realized_pnl 的）
    - watchlist：has_position 字段也用 shares>0 判定（真正持有才标红）
    """
    if type_ and type_ not in _VALID_TYPES:
        raise ValueError(f"type 必须是 {_VALID_TYPES} 或 None")
    with _DB_LOCK, _get_conn() as conn:
        if type_ == PORTFOLIO:
            cur = conn.execute(
                "SELECT * FROM holdings WHERE type = ? AND shares > 0 ORDER BY added_at DESC",
                (type_,))
        elif type_:
            cur = conn.execute(
                "SELECT * FROM holdings WHERE type = ? ORDER BY added_at DESC",
                (type_,))
        else:
            # None：全部（含幽灵，给后台聚合用）
            cur = conn.execute(
                "SELECT * FROM holdings ORDER BY type, added_at DESC")
        items = [_row_to_dict(r) for r in cur.fetchall()]

        # 自选项加 has_position 字段：真正持有（shares>0）才算
        if type_ == WATCHLIST and items:
            held = set(r["code"] for r in conn.execute(
                "SELECT code FROM holdings WHERE type = 'portfolio' AND shares > 0"
            ).fetchall())
            for it in items:
                it["has_position"] = it["code"] in held
        return items


def codes_of(type_: str) -> List[str]:
    """快速取某类型下的所有股票代码（按添加时间倒序）。"""
    return [item["code"] for item in list_all(type_)]


def codes_missing_industry() -> List[str]:
    """返回所有 industry 仍为 NULL 的代码（去重）。"""
    with _DB_LOCK, _get_conn() as conn:
        cur = conn.execute(
            "SELECT DISTINCT code FROM holdings WHERE industry IS NULL OR industry = ''"
        )
        return [r["code"] for r in cur.fetchall()]


def set_industry(code: str, industry: Optional[str]) -> None:
    """把某 code 的所有记录（watchlist + portfolio）industry 一次写好。"""
    if not industry:
        return
    with _DB_LOCK, _get_conn() as conn:
        conn.execute(
            "UPDATE holdings SET industry = ? WHERE code = ?",
            (industry, code),
        )


def set_names_batch(code_to_name: Dict[str, str]) -> None:
    """
    批量持久化股票名称（同 code 的两条记录 watchlist+portfolio 一次写完）。
    已有非空 name 的不覆盖（避免抖动名导致数据脏）。
    """
    if not code_to_name:
        return
    with _DB_LOCK, _get_conn() as conn:
        for code, name in code_to_name.items():
            if not name:
                continue
            # 清掉空白字符（Sina 偶尔会返回"五 粮 液" 这样空格分隔）
            clean = name.strip().replace(" ", "")
            if not clean:
                continue
            conn.execute(
                "UPDATE holdings SET name = ? WHERE code = ? AND (name IS NULL OR name = '')",
                (clean, code),
            )


def _get_by_code_type(code: str, type_: str) -> Optional[Dict[str, Any]]:
    with _DB_LOCK, _get_conn() as conn:
        cur = conn.execute(
            "SELECT * FROM holdings WHERE code = ? AND type = ?", (code, type_))
        row = cur.fetchone()
        return _row_to_dict(row) if row else None


def buy(code: str, price: float, shares: int,
        trade_date: Optional[str] = None) -> Dict[str, Any]:
    """
    买入：upsert 到 portfolio 池子。
    - 已有持仓：加权平均成本 + 累加股数
    - 新建持仓：从 watchlist 继承 notes / 目标价（如果存在）
    - 同时写一条 transactions 流水（事实层）
    返回更新后的 portfolio 记录。
    """
    code = code.strip()
    if not code:
        raise ValueError("股票代码不能为空")
    if price <= 0 or shares <= 0:
        raise ValueError("买入价格和股数必须大于 0")

    # 延迟 import 避免循环（transactions 也会 init_db 同一个 db 文件）
    from engine import transactions as tx
    tx.record(code, tx.BUY, price, shares, trade_date=trade_date)

    existing = _get_by_code_type(code, PORTFOLIO)
    if existing:
        old_cost   = existing["cost_price"] or 0.0
        old_shares = existing["shares"]     or 0
        total_cost   = old_cost * old_shares + price * shares
        total_shares = old_shares + shares
        new_cost = total_cost / total_shares if total_shares else price
        with _DB_LOCK, _get_conn() as conn:
            cur = conn.execute("""
                UPDATE holdings
                   SET cost_price = ?, shares = ?, updated_at = ?
                 WHERE id = ?
                RETURNING *
            """, (new_cost, total_shares, time.time(), existing["id"]))
            return _row_to_dict(cur.fetchone())

    # 新建 portfolio。看 watchlist 是否有同 code 可继承 notes / 目标
    # （add() 内部会自动 mirror 到 watchlist，所以这里不用单独处理）
    watch = _get_by_code_type(code, WATCHLIST)
    return add(
        code=code,
        type_=PORTFOLIO,
        cost_price=price,
        shares=shares,
        notes=watch["notes"] if watch else None,
        sell_conditions=watch["sell_conditions"] if watch else None,
        target_price=watch["target_price"] if watch else None,
        target_pct=watch["target_pct"] if watch else None,
    )


def sell(code: str, price: float, shares: int,
         trade_date: Optional[str] = None) -> Dict[str, Any]:
    """
    卖出：从 portfolio 扣减股数。
    - shares 大于当前持股 → 报错
    - 全部清仓（new_shares == 0）→ 删除 portfolio 记录
    - 同时写一条 transactions 流水（事实层）
    返回：{ closed: bool, realized_pnl: float, item: dict 或 None }
    """
    code = code.strip()
    if price <= 0 or shares <= 0:
        raise ValueError("卖出价格和股数必须大于 0")

    existing = _get_by_code_type(code, PORTFOLIO)
    if not existing:
        raise ValueError("没有此持仓，无法卖出")

    old_shares = existing["shares"] or 0
    if shares > old_shares:
        raise ValueError(f"卖出股数({shares})超过持股({old_shares})")

    from engine import transactions as tx
    tx.record(code, tx.SELL, price, shares, trade_date=trade_date)

    cost_price   = existing["cost_price"] or 0.0
    realized_pnl = (price - cost_price) * shares
    new_shares   = old_shares - shares

    if new_shares == 0:
        # 全部清仓：保留记录作为"幽灵"（shares=0, cost=0），但累加 realized_pnl
        # 这样同日再次买回同一只票时，cost/shares 会被复活，已实现盈亏不丢
        # （彻底删除请走 /api/my/{id} DELETE）
        prev_realized = existing.get("realized_pnl") or 0.0
        new_realized = prev_realized + realized_pnl
        with _DB_LOCK, _get_conn() as conn:
            conn.execute("""
                UPDATE holdings
                   SET shares = 0, cost_price = 0, realized_pnl = ?, updated_at = ?
                 WHERE id = ?
            """, (new_realized, time.time(), existing["id"]))
        return {
            "closed": True,
            "realized_pnl": realized_pnl,
            "cumulative_realized": new_realized,
            "item": None,
        }

    # 部分卖出：成本不变（卖出不影响平均成本），仅减股
    # 同时累加 realized_pnl 到记录，让 UI 上「累计盈亏」不会因股数减少而缩水
    prev_realized = existing.get("realized_pnl") or 0.0
    new_realized = prev_realized + realized_pnl
    with _DB_LOCK, _get_conn() as conn:
        cur = conn.execute("""
            UPDATE holdings
               SET shares = ?, realized_pnl = ?, updated_at = ?
             WHERE id = ?
            RETURNING *
        """, (new_shares, new_realized, time.time(), existing["id"]))
        return {
            "closed": False,
            "realized_pnl": realized_pnl,            # 本次卖出实现的盈亏
            "cumulative_realized": new_realized,     # 该持仓累计已实现
            "item": _row_to_dict(cur.fetchone()),
        }


def apply_replay(code: str) -> Dict[str, Any]:
    """
    把 transactions 流水重算结果同步到 holdings 表（覆盖 cost_price / shares / realized_pnl）。
    - shares > 0 且有 portfolio → 更新 cost_price / shares / realized_pnl
    - shares > 0 且无 portfolio → 新建（继承 watchlist 的 notes / 目标价）
    - shares == 0 且有 portfolio → 删除 portfolio 记录（watchlist 保留）
    - shares == 0 且无 portfolio → 无操作

    返回：{ action: 'updated'|'created'|'closed'|'noop', state: replay_state, item: dict|None }
    """
    code = (code or "").strip()
    if not code:
        raise ValueError("股票代码不能为空")

    from engine import transactions as tx
    state = tx.replay(code)
    shares = state["shares"]
    cost   = state["cost_price"]
    realized = state["realized_pnl"]

    existing = _get_by_code_type(code, PORTFOLIO)
    now = time.time()

    if shares > 0 and existing:
        with _DB_LOCK, _get_conn() as conn:
            cur = conn.execute("""
                UPDATE holdings
                   SET cost_price = ?, shares = ?, realized_pnl = ?, updated_at = ?
                 WHERE id = ?
                RETURNING *
            """, (cost, shares, realized, now, existing["id"]))
            return {"action": "updated", "state": state, "item": _row_to_dict(cur.fetchone())}

    if shares > 0 and not existing:
        watch = _get_by_code_type(code, WATCHLIST)
        item = add(
            code=code,
            type_=PORTFOLIO,
            cost_price=cost,
            shares=shares,
            notes=watch["notes"] if watch else None,
            sell_conditions=watch["sell_conditions"] if watch else None,
            target_price=watch["target_price"] if watch else None,
            target_pct=watch["target_pct"] if watch else None,
        )
        # add() 不写 realized_pnl，补一次
        if realized:
            with _DB_LOCK, _get_conn() as conn:
                conn.execute(
                    "UPDATE holdings SET realized_pnl = ? WHERE code = ? AND type = ?",
                    (realized, code, PORTFOLIO))
                item["realized_pnl"] = realized
        return {"action": "created", "state": state, "item": item}

    if shares == 0 and existing:
        # 同 sell() 清仓：保留 ghost 记录 + 累计 realized_pnl
        with _DB_LOCK, _get_conn() as conn:
            conn.execute("""
                UPDATE holdings
                   SET shares = 0, cost_price = 0, realized_pnl = ?, updated_at = ?
                 WHERE id = ?
            """, (realized, now, existing["id"]))
        return {"action": "closed", "state": state, "item": None}

    return {"action": "noop", "state": state, "item": None}


# 模块加载时确保表存在
init_db()
