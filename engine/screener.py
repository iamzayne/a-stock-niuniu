"""
价值观筛选器（Screener）：8 套预设策略模板。

数据复用：依赖已有的 daily cache（业绩预告 / 涨停股池 / 龙虎榜 / 风险池），
不引入新数据源，秒级响应。

策略类型：
  A. discovery — 从 pool 里找符合主张的候选
  B. risk      — 反向筛「不要碰」
"""
from __future__ import annotations

import logging
from typing import List, Dict, Any, Optional

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────
# 策略模板定义
# ─────────────────────────────────────────────
STRATEGIES: List[Dict[str, Any]] = [
    {
        "id":          "growth_accel",
        "name":        "业绩预增加速器",
        "tagline":     "找业绩增长强劲且加速的股票",
        "rationale":   "业绩持续高增 + 加速度 = 资金会跟进。比「听消息」靠谱得多。",
        "kind":        "discovery",
        "data_source": "yjyg",
        "params": {
            "types":     ["预增", "略增", "续盈", "扭亏"],
            "min_growth": 30,        # 增长 ≥ 30%
            "top_n":     30,
        },
    },
    {
        "id":          "turnaround",
        "name":        "扭亏新生股",
        "tagline":     "找走出亏损 → 业绩翻正的拐点",
        "rationale":   "从亏到盈的拐点公司，常伴随基本面反转，是中长期机会的温床。",
        "kind":        "discovery",
        "data_source": "yjyg",
        "params": {
            "types":  ["扭亏"],
            "top_n":  30,
        },
    },
    {
        "id":          "lhb_inst",
        "name":        "龙虎榜机构买入",
        "tagline":     "找今日机构净买入的标的",
        "rationale":   "龙虎榜里出现「N 家机构买入」的票，反映机构看法一致，比游资接力更稳。",
        "kind":        "discovery",
        "data_source": "lhb",
        "params": {
            "min_net_buy_yi": 0.5,      # 净买额 ≥ 5000 万
            "must_inst":      True,     # 解读里必须含"机构"
            "top_n":          30,
        },
    },
    {
        "id":          "limit_streak",
        "name":        "连板天梯",
        "tagline":     "今日 2 板及以上的强势股",
        "rationale":   "连板 = 资金共识强烈。但同时风险高，仅适合理解高位博弈的人。",
        "kind":        "discovery",
        "data_source": "zt_pool",
        "params": {
            "min_streak": 2,
            "top_n":      30,
        },
    },
    {
        "id":          "loss_warning",
        "name":        "业绩预亏雷区",
        "tagline":     "反向 — 这些股最新季度预亏/预减，建议避开",
        "rationale":   "再好的研报也救不了亏损的票。预亏是最强的看空信号。",
        "kind":        "risk",
        "data_source": "yjyg",
        "params": {
            "types": ["预亏", "首亏", "续亏", "预减"],
            "top_n": 30,
        },
    },
    {
        "id":          "inst_zt_combo",
        "name":        "资金接力 × 涨停",
        "tagline":     "今日涨停 + 龙虎榜机构净买，双重确认",
        "rationale":   "单纯涨停可能是游资拉高，叠加机构净买入 = 真有人在加仓。",
        "kind":        "discovery",
        "data_source": "combo",
        "params": {
            "min_inst_net_buy_yi": 0.3,
            "top_n":               20,
        },
    },
    {
        "id":          "big_seal",
        "name":        "大单封板",
        "tagline":     "封板资金 ≥ 5 亿的涨停股 — 主力盘踞",
        "rationale":   "封板资金大 = 主力舍得砸钱锁仓，远高于游资几千万拉一下就跑。",
        "kind":        "discovery",
        "data_source": "zt_pool",
        "params": {
            "min_seal_yi": 5,
            "top_n":       20,
        },
    },
    {
        "id":          "inst_crowd",
        "name":        "机构席位扎堆",
        "tagline":     "龙虎榜上 ≥ 3 家机构净买入",
        "rationale":   "1 家机构买可能是误判，3 家以上意见一致 = 机构内参共识。",
        "kind":        "discovery",
        "data_source": "lhb",
        "params": {
            "min_inst_count": 3,
            "top_n":          20,
        },
    },
]


# ─────────────────────────────────────────────
# 数据池获取（复用已有 cache）
# ─────────────────────────────────────────────
def _get_yjyg_pool() -> List[Dict[str, Any]]:
    """业绩预告池 — 重拉全量（含正面预告，risk_inbox 仅缓存负面）。"""
    from engine import risk_inbox
    try:
        import akshare as ak
        period = risk_inbox._latest_report_period()
        df = ak.stock_yjyg_em(date=period)
        if df is None or df.empty:
            return []
        # 仅取归母净利润，避免同公司多行（净利润 / 扣非 / 营收等）
        col_ind = df.get("预测指标").astype(str)
        df = df[col_ind.str.contains("归属于上市公司股东的净利润", na=False) |
                col_ind.str.contains("^净利润$", na=False, regex=True)]
        # 按 code 去重，保留增长率绝对值最大的那一行
        by_code: Dict[str, Dict[str, Any]] = {}
        for _, r in df.iterrows():
            code = str(r.get("股票代码") or "").zfill(6)
            try:
                growth = float(r.get("业绩变动幅度") or 0)
            except (ValueError, TypeError):
                growth = None
            entry = {
                "code":     code,
                "name":     r.get("股票简称"),
                "type":     str(r.get("预告类型") or ""),
                "growth":   growth,
                "reason":   r.get("业绩变动原因"),
                "pub_date": str(r.get("公告日期") or ""),
            }
            cur = by_code.get(code)
            if cur is None or (growth is not None and abs(growth) > abs(cur.get("growth") or 0)):
                by_code[code] = entry
        return list(by_code.values())
    except Exception as e:
        logger.warning("yjyg pool 拉取失败: %s", str(e)[:120])
        return []


def _get_lhb_pool() -> List[Dict[str, Any]]:
    """龙虎榜池 — 从 dashboard 当日 snapshot 拿"""
    try:
        from engine import snapshots, dashboard
        snap = snapshots.get(dashboard.trading_date_for_anchor())
        if not snap:
            return []
        lhb = (snap.get("payload") or {}).get("lhb") or {}
        return lhb.get("top") or []
    except Exception as e:
        logger.info("lhb pool 失败: %s", str(e)[:80])
        return []


def _get_zt_pool() -> List[Dict[str, Any]]:
    """涨停股池 — 从 dashboard 当日 snapshot 拿"""
    try:
        from engine import snapshots, dashboard
        snap = snapshots.get(dashboard.trading_date_for_anchor())
        if not snap:
            return []
        zt = (snap.get("payload") or {}).get("zt_pool") or {}
        # dashboard 里只缓存了 top 5，需要重拉全量
        # 简化：直接重拉
    except Exception as e:
        logger.info("zt pool snapshot 读取失败: %s", str(e)[:80])

    # 直接调 akshare 拉全量
    try:
        import akshare as ak
        from engine import dashboard
        today = dashboard.latest_close_anchor().strftime("%Y%m%d")
        df = ak.stock_zt_pool_em(date=today)
        if df is None or df.empty:
            return []
        out = []
        for _, r in df.iterrows():
            try:
                streak = int(r.get("连板数", 0))
                seal_amt = float(r.get("封板资金") or 0)
                chg = float(r.get("涨跌幅") or 0)
            except (ValueError, TypeError):
                continue
            out.append({
                "code":        str(r.get("代码") or "").zfill(6),
                "name":        r.get("名称"),
                "streak":      streak,
                "seal_amount": seal_amt,
                "change_pct":  chg,
                "industry":    r.get("所属行业"),
            })
        return out
    except Exception as e:
        logger.info("zt pool 拉取失败: %s", str(e)[:120])
        return []


# ─────────────────────────────────────────────
# 策略应用
# ─────────────────────────────────────────────
def apply_strategy(strategy_id: str) -> Dict[str, Any]:
    """跑某策略，返回 {strategy_meta, items[], generated_at}"""
    meta = next((s for s in STRATEGIES if s["id"] == strategy_id), None)
    if not meta:
        return {"error": f"未知策略：{strategy_id}", "items": []}

    params = meta["params"]
    items: List[Dict[str, Any]] = []

    if meta["data_source"] == "yjyg":
        pool = _get_yjyg_pool()
        for p in pool:
            if p["type"] not in params.get("types", []):
                continue
            if "min_growth" in params:
                if p.get("growth") is None or p["growth"] < params["min_growth"]:
                    continue
            items.append({
                "code":   p["code"],
                "name":   p["name"],
                "metric": f"{p['type']} · 增长 {p.get('growth','—'):.1f}%" if p.get("growth") is not None else p["type"],
                "extra":  (p.get("reason") or "")[:60],
                "kind":   "forecast",
            })
        # 按 growth 排序：上涨类降序，下跌类升序（负的最大放最前）
        if "min_growth" in params:
            items.sort(key=lambda x: float(x["metric"].split("增长 ")[-1].rstrip("%")) if "增长 " in x["metric"] else 0, reverse=True)
        else:
            items.sort(key=lambda x: x["code"])

    elif meta["data_source"] == "lhb":
        pool = _get_lhb_pool()
        import re as _re
        for p in pool:
            nb = (p.get("net_buy") or 0) / 1e8   # 元 → 亿
            if nb < params.get("min_net_buy_yi", 0):
                continue
            ann = str(p.get("annotation") or "")
            if params.get("must_inst") and "机构" not in ann:
                continue
            # 解析 "N 家机构买入"
            if "min_inst_count" in params:
                m = _re.search(r"(\d+)\s*家机构买入", ann)
                inst_count = int(m.group(1)) if m else 0
                if inst_count < params["min_inst_count"]:
                    continue
            items.append({
                "code":   p["code"],
                "name":   p["name"],
                "metric": f"净买 {nb:+.2f} 亿 · 涨跌 {(p.get('change_pct') or 0):+.2f}%",
                "extra":  ann,
                "kind":   "lhb",
            })
        items.sort(key=lambda x: float(x["metric"].split("净买 ")[-1].split(" 亿")[0]), reverse=True)

    elif meta["data_source"] == "zt_pool":
        pool = _get_zt_pool()
        for p in pool:
            if p["streak"] < params.get("min_streak", 1):
                continue
            seal_yi = p["seal_amount"] / 1e8
            if "min_seal_yi" in params and seal_yi < params["min_seal_yi"]:
                continue
            items.append({
                "code":   p["code"],
                "name":   p["name"],
                "metric": f"{p['streak']} 板 · 封单 {seal_yi:.2f} 亿",
                "extra":  p.get("industry") or "",
                "kind":   "zt",
            })
        items.sort(key=lambda x: (
            -int(x["metric"].split(" 板")[0]),
            -float(x["metric"].split("封单 ")[-1].split(" 亿")[0]),
        ))

    elif meta["data_source"] == "combo":
        # 涨停 ∩ 龙虎榜机构净买
        zt = {p["code"]: p for p in _get_zt_pool()}
        lhb = _get_lhb_pool()
        min_buy = params.get("min_inst_net_buy_yi", 0)
        for p in lhb:
            code = p.get("code")
            if code not in zt:
                continue
            nb = (p.get("net_buy") or 0) / 1e8
            if nb < min_buy:
                continue
            ann = str(p.get("annotation") or "")
            if "机构" not in ann:
                continue
            zt_info = zt[code]
            items.append({
                "code":   code,
                "name":   p["name"],
                "metric": f"{zt_info['streak']} 板 · 机构净买 {nb:+.2f} 亿",
                "extra":  ann,
                "kind":   "combo",
            })
        items.sort(key=lambda x: float(x["metric"].split("机构净买 ")[-1].split(" 亿")[0]), reverse=True)

    # 截断 top_n
    top_n = params.get("top_n", 30)
    items = items[:top_n]

    return {
        "strategy":     meta,
        "items":        items,
        "total":        len(items),
    }


def list_strategies() -> List[Dict[str, Any]]:
    """返回策略元信息（不含 params 内部细节）。"""
    return [
        {
            "id":        s["id"],
            "name":      s["name"],
            "tagline":   s["tagline"],
            "rationale": s["rationale"],
            "kind":      s["kind"],
        }
        for s in STRATEGIES
    ]
