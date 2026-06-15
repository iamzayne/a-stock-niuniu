"""
复盘看板数据层。

数据组成：
  · indices      — 大盘指数（上证 / 深证 / 创业板），Sina 直连
  · breadth      — 涨跌家数 / 涨停 / 跌停 / 活跃度（akshare stock_market_activity_legu）
  · sectors      — 板块涨跌（同花顺，含净流入 / 领涨股）
  · north_flow   — 北向资金日净流入（已停发标记）

锚点缓存：所有数据共用「最近一个 15:00 收盘」锚点，
snapshot.updated_at < 锚点才重拉，否则直接读缓存。
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta
from typing import Optional, Dict, Any, List

import httpx

logger = logging.getLogger(__name__)

# ────────────────────────────────────────
# 锚点：最近一个 15:00（收盘）
# ────────────────────────────────────────
def _prev_trading_day(dt: datetime) -> datetime:
    """跳回上一交易日（仅按周末判断；不查节假日）。"""
    d = dt - timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def latest_close_anchor(now: Optional[datetime] = None) -> datetime:
    """
    返回最近一个交易日 15:00 的 datetime。
    周末访问时落到上周五 15:00；盘前访问时落到上一交易日 15:00。
    """
    now = now or datetime.now()
    today_15 = now.replace(hour=15, minute=0, second=0, microsecond=0)
    if now.weekday() >= 5:
        # 周末，回到上周五
        return _prev_trading_day(today_15)
    if now < today_15:
        # 盘前 / 盘中（未到 15:00），用上一交易日
        return _prev_trading_day(today_15)
    return today_15


def should_refetch(snapshot_updated_at: float, now: Optional[datetime] = None) -> bool:
    """快照写入时间是否早于最近一个 15:00 锚点？"""
    anchor = latest_close_anchor(now)
    return snapshot_updated_at < anchor.timestamp()


def trading_date_for_anchor(now: Optional[datetime] = None) -> str:
    """返回锚点对应的交易日字符串 YYYY-MM-DD。"""
    return latest_close_anchor(now).strftime("%Y-%m-%d")


# ────────────────────────────────────────
# 大盘指数（Sina 直连）
# ────────────────────────────────────────
_INDICES = [
    ("sh000001", "上证指数"),
    ("sz399001", "深证成指"),
    ("sz399006", "创业板指"),
]


def fetch_indices() -> List[Dict[str, Any]]:
    """三大指数。返回 [{code, name, price, prev_close, change_pct, data_time}]"""
    codes = ",".join(c for c, _ in _INDICES)
    url = f"https://hq.sinajs.cn/list={codes}"
    headers = {"Referer": "https://finance.sina.com.cn"}
    out: List[Dict[str, Any]] = []
    try:
        resp = httpx.get(url, headers=headers, timeout=5.0)
        resp.raise_for_status()
        for line in resp.text.strip().split("\n"):
            m = re.match(r'var hq_str_(\w+)="([^"]*)"', line)
            if not m:
                continue
            code, data = m.group(1), m.group(2)
            parts = data.split(",")
            if len(parts) < 4 or not parts[3]:
                continue
            try:
                price = float(parts[3])
                prev = float(parts[2]) if parts[2] else None
            except ValueError:
                continue
            chg_pct = ((price - prev) / prev * 100) if prev else None
            out.append({
                "code":       code,
                "name":       parts[0] or code,
                "price":      price,
                "prev_close": prev,
                "change_pct": chg_pct,
                "data_date":  parts[30] if len(parts) > 30 and parts[30] else None,
                "data_time":  parts[31] if len(parts) > 31 and parts[31] else None,
            })
    except Exception as e:
        logger.info("fetch_indices 失败: %s", str(e)[:120])
    return out


# ────────────────────────────────────────
# 涨跌家数 + 涨停 / 跌停 / 活跃度
# ────────────────────────────────────────
def fetch_breadth() -> Dict[str, Any]:
    """
    返回 {up, down, flat, limit_up, limit_down, real_limit_up, real_limit_down,
          st_limit_up, st_limit_down, halted, activity, stat_date}
    数据源：akshare stock_market_activity_legu（沪深京三市口径）
    """
    try:
        import akshare as ak
        df = ak.stock_market_activity_legu()
    except Exception as e:
        logger.info("fetch_breadth 失败: %s", str(e)[:120])
        return {}

    out: Dict[str, Any] = {}
    keymap = {
        "上涨":        "up",
        "下跌":        "down",
        "平盘":        "flat",
        "涨停":        "limit_up",
        "跌停":        "limit_down",
        "真实涨停":     "real_limit_up",
        "真实跌停":     "real_limit_down",
        "st st*涨停":   "st_limit_up",
        "st st*跌停":   "st_limit_down",
        "停牌":        "halted",
        "活跃度":       "activity",
        "统计日期":     "stat_date",
    }
    for _, row in df.iterrows():
        item = str(row.get("item") or "").strip()
        val  = row.get("value")
        if item in keymap:
            out[keymap[item]] = val
    return out


# ────────────────────────────────────────
# 板块涨跌（同花顺）
# ────────────────────────────────────────
def fetch_sectors(top_n: int = 5) -> Dict[str, Any]:
    """
    返回 {top_up, top_down, all, by_flow_up, by_flow_down, as_of}
    每项含 name / change_pct / net_flow / up_count / down_count / leader / leader_chg
    数据源：akshare stock_board_industry_summary_ths（同花顺）
    """
    try:
        import akshare as ak
        df = ak.stock_board_industry_summary_ths()
    except Exception as e:
        logger.info("fetch_sectors 失败: %s", str(e)[:120])
        return {"top_up": [], "top_down": [], "all": [], "by_flow_up": [], "by_flow_down": [], "as_of": None}

    if df is None or df.empty:
        return {"top_up": [], "top_down": [], "all": [], "by_flow_up": [], "by_flow_down": [], "as_of": None}

    def row_to_dict(r):
        return {
            "name":       r.get("板块"),
            "change_pct": _safe_float(r.get("涨跌幅")),
            "net_flow":   _safe_float(r.get("净流入")),     # 亿元
            "up_count":   _safe_int(r.get("上涨家数")),
            "down_count": _safe_int(r.get("下跌家数")),
            "leader":     r.get("领涨股"),
            "leader_chg": _safe_float(r.get("领涨股-涨跌幅")),
        }

    all_rows = [row_to_dict(r) for _, r in df.iterrows()]
    sorted_desc = df.sort_values("涨跌幅", ascending=False)
    top_up   = [row_to_dict(r) for _, r in sorted_desc.head(top_n).iterrows()]
    top_down = [row_to_dict(r) for _, r in sorted_desc.tail(top_n).iloc[::-1].iterrows()]

    # 按净流入排序：top 流入 / top 流出
    sorted_flow = df.sort_values("净流入", ascending=False)
    by_flow_up   = [row_to_dict(r) for _, r in sorted_flow.head(top_n).iterrows()]
    by_flow_down = [row_to_dict(r) for _, r in sorted_flow.tail(top_n).iloc[::-1].iterrows()]

    return {
        "top_up":       top_up,
        "top_down":     top_down,
        "all":          all_rows,                    # 全部行业 ~80+ 条
        "by_flow_up":   by_flow_up,
        "by_flow_down": by_flow_down,
        "as_of":        trading_date_for_anchor(),
    }


# ────────────────────────────────────────
# 北向资金日净流入
# ────────────────────────────────────────
def fetch_north_flow() -> Dict[str, Any]:
    """
    北向资金日净流入：2024-08-19 起官方停发。
    返回带 discontinued 标记，前端识别后显示停发说明，不再展示数据。
    """
    return {
        "discontinued": True,
        "note": "北向日净流入自 2024-08-19 起官方停发，仅 T+1 持股变化可查",
    }


# ────────────────────────────────────────
# 涨停股池：连板高度 + 涨停家数 + 封板资金 top
# ────────────────────────────────────────
def fetch_zt_pool() -> Dict[str, Any]:
    """
    返回 {
      max_streak,             # 当日最高连板数
      total_count,            # 涨停总数
      streak_dist,            # {1: 50, 2: 12, 3: 5, ...} 连板分布
      streak_top,             # [{code, name, streak, industry, ...}] 连板 top 5
      seal_top,               # [{code, name, seal_amount}] 封板资金 top 5
      as_of
    }
    """
    today = latest_close_anchor().strftime("%Y%m%d")
    try:
        import akshare as ak
        df = ak.stock_zt_pool_em(date=today)
    except Exception as e:
        logger.info("fetch_zt_pool 失败: %s", str(e)[:120])
        return {}
    if df is None or df.empty:
        return {}

    df = df.copy()
    df["连板数"] = df["连板数"].astype(int)
    df["封板资金"] = df["封板资金"].astype(float)

    streak_dist: Dict[int, int] = {}
    for s in df["连板数"]:
        streak_dist[int(s)] = streak_dist.get(int(s), 0) + 1

    streak_top = []
    for _, r in df.sort_values("连板数", ascending=False).head(5).iterrows():
        streak_top.append({
            "code":     r.get("代码"),
            "name":     r.get("名称"),
            "streak":   int(r.get("连板数", 0)),
            "industry": r.get("所属行业"),
            "change_pct": _safe_float(r.get("涨跌幅")),
        })

    seal_top = []
    for _, r in df.sort_values("封板资金", ascending=False).head(5).iterrows():
        seal_top.append({
            "code":        r.get("代码"),
            "name":        r.get("名称"),
            "seal_amount": _safe_float(r.get("封板资金")),  # 元
            "streak":      int(r.get("连板数", 0)),
            "industry":    r.get("所属行业"),
        })

    # 按行业聚合涨停家数（板块情绪监控用）
    industry_zt: Dict[str, int] = {}
    for _, r in df.iterrows():
        ind = (r.get("所属行业") or "").strip()
        if not ind:
            continue
        industry_zt[ind] = industry_zt.get(ind, 0) + 1
    # 转为 list 并按数量降序
    industry_zt_list = sorted(
        [{"industry": k, "zt_count": v} for k, v in industry_zt.items()],
        key=lambda x: -x["zt_count"],
    )[:10]    # 仅 top 10

    return {
        "max_streak":   int(df["连板数"].max()),
        "total_count":  len(df),
        "streak_dist":  streak_dist,
        "streak_top":   streak_top,
        "seal_top":     seal_top,
        "industry_zt":  industry_zt_list,            # 行业涨停家数 top 10
        "as_of":        trading_date_for_anchor(),
    }


def fetch_zb_pool() -> Dict[str, Any]:
    """炸板股池：返回 {count, blow_rate (相对涨停的占比), as_of}"""
    today = latest_close_anchor().strftime("%Y%m%d")
    try:
        import akshare as ak
        df = ak.stock_zt_pool_zbgc_em(date=today)
    except Exception as e:
        logger.info("fetch_zb_pool 失败: %s", str(e)[:120])
        return {}
    if df is None or df.empty:
        return {"count": 0, "blow_rate": 0.0, "as_of": trading_date_for_anchor()}

    return {
        "count":     len(df),
        "blow_rate": None,   # 需要外面带涨停数才能算，build_payload 里二次算
        "as_of":     trading_date_for_anchor(),
    }


# ────────────────────────────────────────
# 龙虎榜（当日上榜 top 5 by 净买额）
# ────────────────────────────────────────
def fetch_lhb_summary(top_n: int = 5) -> Dict[str, Any]:
    """
    返回 {top: [...], count, as_of}
    锚点：T+0 17:30 后定终，但用 15:00 锚点足够（下次访问会重拉）
    """
    today = latest_close_anchor().strftime("%Y%m%d")
    try:
        import akshare as ak
        df = ak.stock_lhb_detail_em(start_date=today, end_date=today)
    except Exception as e:
        logger.info("fetch_lhb_summary 失败: %s", str(e)[:120])
        return {"top": [], "count": 0, "as_of": trading_date_for_anchor()}
    if df is None or df.empty:
        return {"top": [], "count": 0, "as_of": trading_date_for_anchor()}

    df = df.copy()
    df["龙虎榜净买额"] = df["龙虎榜净买额"].astype(float)
    top_rows = df.sort_values("龙虎榜净买额", ascending=False).head(top_n)
    top = []
    for _, r in top_rows.iterrows():
        top.append({
            "code":       r.get("代码"),
            "name":       r.get("名称"),
            "change_pct": _safe_float(r.get("涨跌幅")),
            "net_buy":    _safe_float(r.get("龙虎榜净买额")),     # 元
            "reason":     r.get("上榜原因"),
            "annotation": r.get("解读"),                       # 「N 家机构买入，成功率 XX%」
        })

    return {
        "top":   top,
        "count": len(df),
        "as_of": trading_date_for_anchor(),
    }


# ────────────────────────────────────────
# 工具
# ────────────────────────────────────────
def _safe_float(v) -> Optional[float]:
    try:
        if v is None:
            return None
        return float(v)
    except (ValueError, TypeError):
        return None


def _safe_int(v) -> Optional[int]:
    try:
        if v is None:
            return None
        return int(v)
    except (ValueError, TypeError):
        return None


# ────────────────────────────────────────
# 顶层编排（带缓存）
# ────────────────────────────────────────
def build_payload() -> Dict[str, Any]:
    """
    串行拉取所有数据，组成完整 payload。
    返回的 fetched_at 是 unix 秒；下层据此判定是否要重拉。
    """
    fetched_at = datetime.now().timestamp()
    zt = fetch_zt_pool()
    zb = fetch_zb_pool()
    # 二次派生炸板率：炸板 / (涨停 + 炸板)
    if zt and zb and zt.get("total_count") is not None:
        denom = zt["total_count"] + (zb.get("count") or 0)
        zb["blow_rate"] = (zb.get("count", 0) / denom * 100) if denom else 0.0

    return {
        "fetched_at":    fetched_at,
        "trading_date":  trading_date_for_anchor(),
        "indices":       fetch_indices(),
        "breadth":       fetch_breadth(),
        "sectors":       fetch_sectors(top_n=5),
        "north_flow":    fetch_north_flow(),
        "zt_pool":       zt,
        "zb_pool":       zb,
        "lhb":           fetch_lhb_summary(top_n=5),
    }
