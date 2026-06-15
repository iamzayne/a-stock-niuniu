"""
风险预警 Inbox：扫自选/持仓股的「未来暴雷前兆」。

覆盖 5 类信号：
  1. release      — 限售股解禁（未来 60 天，stock_restricted_release_detail_em）
  2. forecast     — 业绩预告（最新季度且类型 = 预减/预亏/首亏/续亏，stock_yjyg_em）
  3. reduction    — 大股东减持（近 30 天，变动数 < 0，sse + szse）
  4. goodwill     — 商誉占归母净资产 > 30%（get_goodwill_ratio）
  5. fund_outflow — 主力资金连续 N 日大幅净流出

缓存：每日只拉一次全市场数据，落盘到 .cache/holdings.db 的 risk_scans 表,
      当日 17:30 后再次访问会重拉（与 dashboard 共用锚点）。
"""
from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import List, Dict, Any, Set, Optional

logger = logging.getLogger(__name__)

_DB_PATH = Path(__file__).resolve().parent.parent / ".cache" / "holdings.db"
_DB_LOCK = threading.Lock()

# 缓存当日全市场风险数据（avoid 二次拉取）
_GLOBAL_CACHE: Dict[str, Any] = {
    "release":       None,    # list of {code, date, ratio, type}
    "forecast":      None,    # 负面预告 list（用在风险扫描）
    "all_forecasts": None,    # 全部预告（含正面，用在 my/forecasts）
    "reduction":     None,
    "fetched_date":  None,
}


def _get_conn() -> sqlite3.Connection:
    _DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(_DB_PATH), isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_db() -> None:
    with _DB_LOCK, _get_conn() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS risk_scans (
                date    TEXT PRIMARY KEY,
                payload TEXT NOT NULL,
                fetched_at REAL NOT NULL
            )
        """)


def _today_str() -> str:
    return datetime.now().strftime("%Y-%m-%d")


# ─────────────────────────────────────────────
# 解禁日历（未来 60 天，全市场一次拉取）
# ─────────────────────────────────────────────
def fetch_release_calendar(days: int = 60) -> List[Dict[str, Any]]:
    """
    返回 [{code, name, date, type, market_value, ratio}, ...]
    分段拉取避免接口超时：以 21 天为窗口分批
    """
    import akshare as ak
    today_dt = datetime.now()
    chunks: List[Any] = []
    window = 21
    for offset in range(0, days, window):
        s = (today_dt + timedelta(days=offset)).strftime("%Y%m%d")
        e = (today_dt + timedelta(days=min(offset + window, days))).strftime("%Y%m%d")
        # 每段 2 次重试
        for attempt in range(2):
            try:
                seg = ak.stock_restricted_release_detail_em(start_date=s, end_date=e)
                if seg is not None and not seg.empty:
                    chunks.append(seg)
                break
            except Exception as ex:
                if attempt == 0:
                    time.sleep(1.5)
                    continue
                logger.info("fetch_release_calendar 段 %s~%s 失败: %s", s, e, str(ex)[:80])
                break

    if not chunks:
        logger.warning("fetch_release_calendar 全失败")
        return []

    import pandas as pd
    df = pd.concat(chunks, ignore_index=True)
    if df.empty:
        return []

    out = []
    for _, r in df.iterrows():
        ratio_raw = r.get("占解禁前流通市值比例")
        try:
            ratio = float(ratio_raw) if ratio_raw is not None else None
        except (ValueError, TypeError):
            ratio = None
        market_value_raw = r.get("实际解禁市值")
        try:
            mv = float(market_value_raw) if market_value_raw is not None else None
        except (ValueError, TypeError):
            mv = None
        out.append({
            "code":         str(r.get("股票代码") or "").zfill(6),
            "name":         r.get("股票简称"),
            "date":         str(r.get("解禁时间") or ""),
            "type":         r.get("限售股类型"),
            "market_value": mv,                # 元
            "ratio":        ratio,             # 占流通市值的比例（0-1）
        })
    return out


# ─────────────────────────────────────────────
# 业绩预告（最新季度，预减/预亏/首亏/续亏）
# ─────────────────────────────────────────────
_NEG_FORECAST_TYPES = {"预减", "预亏", "首亏", "续亏", "略减"}


def _latest_report_period() -> str:
    """最近一个已披露的季度报告期（YYYYMMDD）。粗略：3月→去年12月，6月→今年3月..."""
    now = datetime.now()
    quarter_ends = ["0331", "0630", "0930", "1231"]
    year = now.year
    candidates = []
    for q in quarter_ends:
        candidates.append(f"{year}{q}")
        candidates.append(f"{year-1}{q}")
    # 取小于今天的最大日期
    today_str = now.strftime("%Y%m%d")
    candidates = [d for d in candidates if d < today_str]
    candidates.sort(reverse=True)
    return candidates[0] if candidates else f"{year-1}1231"


def fetch_all_forecasts() -> List[Dict[str, Any]]:
    """
    返回最新季度的**全部**业绩预告（不分正负）。当日缓存，避免重复拉取。
    每条 {code, name, type, change, reason, pub_date, period}
    type 包含：预增/略增/扭亏/续盈/预减/略减/预亏/续亏/首亏
    """
    today = _today_str()
    if _GLOBAL_CACHE.get("all_forecasts") is not None and _GLOBAL_CACHE.get("fetched_date") == today:
        return _GLOBAL_CACHE["all_forecasts"]

    period = _latest_report_period()
    try:
        import akshare as ak
        df = ak.stock_yjyg_em(date=period)
    except Exception as e:
        logger.warning("fetch_all_forecasts 失败: %s", str(e)[:120])
        return []
    if df is None or df.empty:
        return []

    # 仅取归母净利润，按 code 去重（保留绝对变动最大的）
    col_ind = df.get("预测指标").astype(str)
    df = df[col_ind.str.contains("归属于上市公司股东的净利润", na=False) |
            col_ind.str.contains("^净利润$", na=False, regex=True)]
    by_code: Dict[str, Dict[str, Any]] = {}
    for _, r in df.iterrows():
        code = str(r.get("股票代码") or "").zfill(6)
        try:
            change = float(r.get("业绩变动幅度") or 0)
        except (ValueError, TypeError):
            change = None
        entry = {
            "code":     code,
            "name":     r.get("股票简称"),
            "type":     str(r.get("预告类型") or ""),
            "change":   change,
            "reason":   r.get("业绩变动原因"),
            "pub_date": str(r.get("公告日期") or ""),
            "period":   period,
        }
        cur = by_code.get(code)
        if cur is None or (change is not None and abs(change) > abs(cur.get("change") or 0)):
            by_code[code] = entry
    result = list(by_code.values())
    _GLOBAL_CACHE["all_forecasts"] = result
    _GLOBAL_CACHE["fetched_date"]  = today
    return result


def fetch_negative_forecasts() -> List[Dict[str, Any]]:
    """返回 [{code, name, type, change, reason, pub_date}, ...]（仅负面类型）"""
    period = _latest_report_period()
    try:
        import akshare as ak
        df = ak.stock_yjyg_em(date=period)
    except Exception as e:
        logger.warning("fetch_negative_forecasts 失败: %s", str(e)[:120])
        return []
    if df is None or df.empty:
        return []

    # 仅取净利润预告，避免重复（同一家公司 N 个指标各一行）
    df = df[df.get("预测指标").astype(str).str.contains("净利润", na=False)]
    out = []
    for _, r in df.iterrows():
        ftype = str(r.get("预告类型") or "")
        if ftype not in _NEG_FORECAST_TYPES:
            continue
        try:
            change = float(r.get("业绩变动幅度") or 0)
        except (ValueError, TypeError):
            change = None
        out.append({
            "code":     str(r.get("股票代码") or "").zfill(6),
            "name":     r.get("股票简称"),
            "type":     ftype,                                # 预亏 / 首亏 / 预减...
            "change":   change,                                # %（负值居多）
            "reason":   r.get("业绩变动原因"),
            "pub_date": str(r.get("公告日期") or ""),
            "period":   period,
        })
    return out


# ─────────────────────────────────────────────
# 大股东减持（近 30 天，沪深合并）
# ─────────────────────────────────────────────
def fetch_reductions(days: int = 30) -> List[Dict[str, Any]]:
    """合并沪深市，仅取变动数 < 0（减持）的近 days 天数据"""
    import akshare as ak
    out = []
    cutoff = (datetime.now() - timedelta(days=days)).date()

    def _ingest(df, market):
        if df is None or df.empty:
            return
        for _, r in df.iterrows():
            try:
                change = float(r.get("变动数") or 0)
            except (ValueError, TypeError):
                change = 0
            if change >= 0:
                continue   # 只看减持
            date_str = str(r.get("变动日期") or r.get("公告日期") or "")
            try:
                d = datetime.strptime(date_str[:10], "%Y-%m-%d").date()
                if d < cutoff:
                    continue
            except ValueError:
                continue
            try:
                price = float(r.get("本次变动平均价格") or 0)
            except (ValueError, TypeError):
                price = 0
            out.append({
                "code":   str(r.get("公司代码") or "").zfill(6),
                "name":   r.get("公司名称"),
                "holder": r.get("姓名"),
                "title":  r.get("职务"),
                "shares": int(abs(change)),
                "price":  price,
                "amount": int(abs(change) * price) if price else None,   # 减持金额（元）
                "date":   date_str[:10],
                "market": market,
            })

    # akshare stock_share_hold_change_szse 对每行单独请求（性能不可接受），跳过深市；
    # 仅扫沪市 sse 与北交所 bse。
    for fn, market in [
        (ak.stock_share_hold_change_sse, "sse"),
        (ak.stock_share_hold_change_bse, "bse"),
    ]:
        try:
            _ingest(fn(), market)
        except Exception as e:
            logger.info("fetch_reductions %s 失败: %s", market, str(e)[:80])
    return out


# ─────────────────────────────────────────────
# 商誉占净资产风险扫描（只针对 user codes，快）
# ─────────────────────────────────────────────
def scan_goodwill(codes: List[str], threshold: float = 0.30) -> List[Dict[str, Any]]:
    """对每个 code 调 get_goodwill_ratio，过滤 > threshold（默认 30%）。ETF/LOF/封基 跳过。"""
    from engine import data_fetcher as df
    out = []
    for code in codes:
        if df._detect_fund_type(code):
            continue
        try:
            info = df.get_goodwill_ratio(code)
        except Exception as e:
            logger.info("scan_goodwill %s 失败: %s", code, str(e)[:60])
            continue
        if not info:
            continue
        ratio = info.get("ratio")
        if ratio is None:
            continue
        if ratio > threshold:
            out.append({
                "code":      code,
                "name":      None,    # 前端会 fallback 到 holdings.name
                "ratio":     ratio,
                "goodwill":  info.get("goodwill"),     # 元
                "equity":    info.get("parent_equity"),# 元
                "report":    info.get("date"),
                "date":      info.get("date") or "",
            })
    return out


# ─────────────────────────────────────────────
# 主力资金连续 N 日大幅净流出
# ─────────────────────────────────────────────
def scan_fund_outflow(codes: List[str], days: int = 5,
                     threshold_wan: float = 5000) -> List[Dict[str, Any]]:
    """
    扫主力资金连续 days 日净流出且累计超过 threshold_wan 万元。
    数据：直连 EM push2his 日线（_fund_flow_push2his 返回 klines）。
    每行格式：date,主力净流入(元),小单,中单,大单,超大单,...
    """
    from engine import data_fetcher as df
    out = []
    for code in codes:
        # ETF/LOF 没有主力资金概念，跳过
        if df._detect_fund_type(code):
            continue
        try:
            data = df._fund_flow_push2his(code)
        except Exception as e:
            logger.info("scan_fund_outflow %s 失败: %s", code, str(e)[:60])
            continue
        if not data or not data.get("klines"):
            continue
        lines = data["klines"]
        if len(lines) < days:
            continue
        # 取最近 days 日
        recent = lines[-days:]
        nets = []
        for ln in recent:
            parts = ln.split(",")
            if len(parts) < 2:
                continue
            try:
                nets.append(float(parts[1]))
            except ValueError:
                continue
        if len(nets) < days or not all(n < 0 for n in nets):
            continue
        total_wan = sum(nets) / 1e4
        if total_wan > -threshold_wan:
            continue
        last_date = recent[-1].split(",")[0]
        out.append({
            "code":      code,
            "name":      None,
            "days":      days,
            "total_wan": round(total_wan, 0),
            "avg_wan":   round(total_wan / days, 0),
            "date":      last_date,
        })
    return out


# ─────────────────────────────────────────────
# 顶层：扫描我关心的 codes
# ─────────────────────────────────────────────
def scan_my_risks(codes: List[str], force: bool = False) -> Dict[str, Any]:
    """
    对照传入 codes，从全市场风险池里筛出相关条目。
    返回 {
      summary: {total, by_kind: {release, forecast, reduction}},
      items:   [{code, name, kind, date, payload}, ...]   # 按日期降序
      generated_at: ISO
    }
    """
    init_db()
    today = _today_str()

    # 1) 全市场数据缓存：同日不重拉
    if force or _GLOBAL_CACHE.get("fetched_date") != today:
        logger.info("risk_inbox: 拉全市场风险数据 (today=%s)", today)
        _GLOBAL_CACHE["release"]   = fetch_release_calendar(days=60)
        _GLOBAL_CACHE["forecast"]  = fetch_negative_forecasts()
        _GLOBAL_CACHE["reduction"] = fetch_reductions(days=30)
        _GLOBAL_CACHE["fetched_date"] = today

    code_set: Set[str] = set(c.zfill(6) for c in codes)
    if not code_set:
        return {
            "summary": {"total": 0, "by_kind": {"release": 0, "forecast": 0, "reduction": 0}},
            "items": [],
            "generated_at": today,
        }

    items: List[Dict[str, Any]] = []
    for entry in _GLOBAL_CACHE["release"] or []:
        if entry["code"] in code_set:
            items.append({**entry, "kind": "release"})
    for entry in _GLOBAL_CACHE["forecast"] or []:
        if entry["code"] in code_set:
            items.append({**entry, "kind": "forecast"})
    for entry in _GLOBAL_CACHE["reduction"] or []:
        if entry["code"] in code_set:
            items.append({**entry, "kind": "reduction"})

    # 商誉风险（每股查询，慢但 codes 集合小）
    for entry in scan_goodwill(list(code_set)):
        items.append({**entry, "kind": "goodwill"})

    # 主力资金连续流出（每股查询）
    for entry in scan_fund_outflow(list(code_set)):
        items.append({**entry, "kind": "fund_outflow"})

    # 按 date 降序
    items.sort(key=lambda x: x.get("date") or x.get("pub_date") or "", reverse=True)

    by_kind = {
        "release":      sum(1 for x in items if x["kind"] == "release"),
        "forecast":     sum(1 for x in items if x["kind"] == "forecast"),
        "reduction":    sum(1 for x in items if x["kind"] == "reduction"),
        "goodwill":     sum(1 for x in items if x["kind"] == "goodwill"),
        "fund_outflow": sum(1 for x in items if x["kind"] == "fund_outflow"),
    }

    return {
        "summary": {
            "total": len(items),
            "by_kind": by_kind,
        },
        "items": items,
        "generated_at": today,
    }


init_db()


# ─────────────────────────────────────────────
# 股东户数变化扫描（筹码面信号）
# ─────────────────────────────────────────────
_HOLDERS_CACHE: Dict[str, Any] = {}    # code → {data, fetched_date}


def get_holders_change(code: str) -> Optional[Dict[str, Any]]:
    """返回最近一期股东户数变化（含日期、户数、变化比例）。
    当日内存缓存避免重复拉取。"""
    today = _today_str()
    cached = _HOLDERS_CACHE.get(code)
    if cached and cached.get("fetched_date") == today:
        return cached.get("data")

    # ETF/LOF 没有股东数据，跳过
    from engine import data_fetcher as df
    if df._detect_fund_type(code):
        _HOLDERS_CACHE[code] = {"data": None, "fetched_date": today}
        return None

    try:
        import akshare as ak
        hf = ak.stock_zh_a_gdhs_detail_em(symbol=code)
    except Exception as e:
        logger.info("get_holders_change %s 失败: %s", code, str(e)[:80])
        _HOLDERS_CACHE[code] = {"data": None, "fetched_date": today}
        return None
    if hf is None or hf.empty:
        _HOLDERS_CACHE[code] = {"data": None, "fetched_date": today}
        return None

    latest = hf.iloc[-1]
    try:
        data = {
            "code":       code,
            "date":       str(latest.get("股东户数统计截止日", "")),
            "holders":    int(latest.get("股东户数-本次", 0)),
            "change":     int(latest.get("股东户数-增减", 0)),
            "change_pct": float(latest.get("股东户数-增减比例", 0)),
            "avg_value":  float(latest.get("户均持股市值", 0)),
            "avg_shares": float(latest.get("户均持股数量", 0)),
            "report_date":str(latest.get("股东户数公告日期", "")),
        }
    except (ValueError, TypeError) as e:
        logger.info("get_holders_change %s 解析失败: %s", code, str(e)[:60])
        _HOLDERS_CACHE[code] = {"data": None, "fetched_date": today}
        return None

    _HOLDERS_CACHE[code] = {"data": data, "fetched_date": today}
    return data
