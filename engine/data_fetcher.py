"""
AkShare 数据获取层。
每个外部调用都包在 try/except 中：失败时返回 None 并记录日志，
调用方负责把 None 标注为"数据获取失败"，不允许残缺数据静默计分。
"""
import logging
from datetime import datetime, timedelta
from typing import Optional, Dict, Any, List

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)


def _col(df: pd.DataFrame, *keywords) -> Optional[str]:
    """模糊匹配列名，返回第一个命中的列名。"""
    for kw in keywords:
        for c in df.columns:
            if kw in str(c):
                return c
    return None


def _safe_float(val) -> Optional[float]:
    try:
        return float(str(val).replace("%", "").replace(",", "").strip())
    except Exception:
        return None


def _akshare_call(func_name: str, **kwargs) -> Optional[pd.DataFrame]:
    """
    统一调用 akshare，失败返回 None。
    日志降级为 INFO：akshare 失败通常会被上层多源 fallback 接住，
    没有必要把它当 WARNING 显示。真正的 WARNING 由顶层 fetcher 在全军覆没时打出。
    """
    try:
        import akshare as ak
        return getattr(ak, func_name)(**kwargs)
    except Exception as e:
        logger.info("AkShare.%s 失败: %s", func_name, str(e)[:120])
        return None


# ─────────────────────────────────────────────
# 市场识别
# ─────────────────────────────────────────────
def detect_market(code: str) -> str:
    if code.startswith("6"):
        return "sh"
    if code.startswith(("0", "3")):
        return "sz"
    return "bj"


# ─────────────────────────────────────────────
# 批量实时行情（价格/名称/成交额）
# 主源：Sina sinajs（单次 HTTP 拿所有码，~1-3s，含名称）
# 备源：AkShare stock_bid_ask_em（EM 端常断，仅作 fallback）
# ─────────────────────────────────────────────
def _sina_batch_spot(codes: List[str]) -> Dict[str, dict]:
    """直连 sinajs，一次性返回所有股票的现价/名称/成交额。"""
    import httpx
    import re

    sina_codes = []
    for c in codes:
        c = c.zfill(6)
        prefix = "sh" if c.startswith(("60", "68", "9")) else "sz"
        sina_codes.append(prefix + c)

    url = f"https://hq.sinajs.cn/list={','.join(sina_codes)}"
    headers = {
        "Referer": "https://finance.sina.com.cn/",
        "User-Agent": "Mozilla/5.0",
    }
    result: Dict[str, dict] = {}
    try:
        resp = httpx.get(url, headers=headers, timeout=6.0)
        resp.raise_for_status()
        for line in resp.text.strip().split("\n"):
            m = re.match(r'var hq_str_(\w+)="([^"]*)"', line)
            if not m:
                continue
            sina_code, data = m.group(1), m.group(2)
            code = sina_code[2:]   # 去掉 sh/sz 前缀
            parts = data.split(",")
            # Sina 字段顺序: [0]名称 [1]今开 [2]昨收 [3]当前价 [4]最高 [5]最低
            #                [8]成交量(股) [9]成交额(元) [30]日期 [31]时间
            if len(parts) < 4 or not parts[3]:
                continue
            price = _safe_float(parts[3])
            if not price:
                continue
            prev_close = _safe_float(parts[2]) if len(parts) > 2 else None
            result[code] = {
                "price":      price,
                "name":       parts[0] or code,
                "prev_close": prev_close,
                "circ_cap":   None,                     # Sina 不返回，留给 pe_pb/value_em 接口
                "amount":     _safe_float(parts[9]) if len(parts) > 9 else None,  # 当日成交额
                "date":       parts[30] if len(parts) > 30 and parts[30] else datetime.now().strftime("%Y-%m-%d"),
                "error":      None,
            }
    except Exception as e:
        logger.info("Sina batch_spot 失败: %s", str(e)[:120])
    return result


def _bid_ask_price(code: str) -> Optional[float]:
    """EM 兜底：逐笔买卖盘，~4s/股。"""
    try:
        import akshare as ak
        df = ak.stock_bid_ask_em(symbol=code)
        if df is None or df.empty:
            return None
        row = df[df.iloc[:, 0] == "最新"]
        return _safe_float(row.iloc[0, 1]) if not row.empty else None
    except Exception as e:
        logger.info("stock_bid_ask_em 失败 %s: %s", code, str(e)[:80])
        return None


def batch_spot(codes: List[str]) -> Dict[str, dict]:
    """
    主：Sina sinajs 单次 HTTP（含名称、现价、成交额）
    兜底：单股缺失的用 EM bid_ask 补现价（无名称）
    """
    today = datetime.now().strftime("%Y-%m-%d")

    # 1) 主路径：Sina
    result = _sina_batch_spot(codes)

    # 2) 兜底：缺失或价格为空的，再走 EM bid_ask
    missing = [c for c in codes if c not in result or not result[c].get("price")]
    if missing:
        import concurrent.futures
        def _one(code: str):
            price = _bid_ask_price(code)
            return code, {
                "price":    price,
                "name":     code,
                "circ_cap": None,
                "date":     today if price else None,
                "error":    None if price else "bid_ask 价格获取失败",
            }
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(len(missing), 5)) as ex:
            for code, info in ex.map(_one, missing):
                if code not in result or not result[code].get("price"):
                    result[code] = info

    # 确保所有 code 都有 entry
    for c in codes:
        if c not in result:
            result[c] = {"price": None, "name": c, "circ_cap": None,
                         "date": None, "error": "全部数据源失败"}
    return result


# ─────────────────────────────────────────────
# 历史日线（双源容错：EastMoney + Sina）
# ─────────────────────────────────────────────
def _hist_em(code: str, start: str, end: str) -> Optional[pd.DataFrame]:
    """东方财富源（columns 为中文，含换手率，数据较完整）"""
    df = _akshare_call(
        "stock_zh_a_hist",
        symbol=code, period="daily",
        start_date=start, end_date=end, adjust="qfq",
    )
    if df is None or df.empty:
        return None
    rename = {
        "日期": "date", "开盘": "open", "收盘": "close",
        "最高": "high", "最低": "low",
        "成交量": "volume", "成交额": "amount", "换手率": "turnover",
    }
    return df.rename(columns={k: v for k, v in rename.items() if k in df.columns})


def _hist_sina(code: str, start: str, end: str) -> Optional[pd.DataFrame]:
    """新浪源。columns 为英文，turnover 是小数（0.0040 表示 0.4%），需乘 100。"""
    market = detect_market(code)
    if market == "bj":
        return None   # Sina 不覆盖北交所
    symbol = f"{market}{code}"   # 形如 sh600519 / sz000858
    df = _akshare_call(
        "stock_zh_a_daily",
        symbol=symbol, adjust="qfq",
        start_date=start, end_date=end,
    )
    if df is None or df.empty:
        return None
    df = df.copy()
    if "turnover" in df.columns:
        df["turnover"] = pd.to_numeric(df["turnover"], errors="coerce") * 100
    return df


def _hist_tencent(code: str, count: int = 180) -> Optional[pd.DataFrame]:
    """腾讯日线直连。无频率限制。"""
    import httpx, json
    market = detect_market(code)
    if market == "bj":
        return None
    symbol = f"{market}{code}"
    url = f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param={symbol},day,,,{count},qfq"
    try:
        with httpx.Client(timeout=8.0, follow_redirects=True) as client:
            resp = client.get(url)
            resp.raise_for_status()
            data = resp.json().get("data", {}).get(symbol, {})
            # 字段：qfqday > day（指数）
            buf = data.get("qfqday") or data.get("day")
            if not buf:
                return None
            # 列数：有的股票返回 6 列 [date,open,close,high,low,volume]
            #       有的返回 7 列 [date,open,close,high,low,volume,amount]（成交额）
            n_cols = len(buf[0])
            base_cols = ["date", "open", "close", "high", "low", "volume"]
            if n_cols == 6:
                cols = base_cols
            elif n_cols == 7:
                cols = base_cols + ["amount"]
            else:
                # 防御性：取前 6 列保底
                cols = base_cols
                buf = [row[:6] for row in buf]
            df = pd.DataFrame(buf, columns=cols)
            for c in ["open", "close", "high", "low", "volume", "amount"]:
                if c in df.columns:
                    df[c] = pd.to_numeric(df[c], errors="coerce")
            # 腾讯的 volume 单位是"手"（100 股），需 × 100 才与 amount 一致
            # 如果没有 amount，用 volume × close × 100 估算（hands → shares）
            if "amount" not in df.columns and "volume" in df.columns and "close" in df.columns:
                df["amount"] = df["volume"] * df["close"] * 100
            return df
    except Exception as e:
        logger.info("Tencent hist_daily 失败 %s: %s", code, str(e)[:80])
        return None


def hist_daily(code: str, days: int = 90) -> Optional[pd.DataFrame]:
    end = datetime.now()
    start = end - timedelta(days=int(days * 1.9))
    s_str = start.strftime("%Y%m%d")
    e_str = end.strftime("%Y%m%d")

    # 主源：腾讯直连
    df = _hist_tencent(code, count=int(days * 1.5))
    # 备 1：EastMoney（含换手率）
    if df is None or df.empty:
        df = _hist_em(code, s_str, e_str)
    # 备 2：Sina
    if df is None or df.empty:
        logger.info("EM hist_daily 失败 %s，降级 Sina", code)
        df = _hist_sina(code, s_str, e_str)
    if df is None or df.empty:
        return None

    if "date" in df.columns:
        df["date"] = pd.to_datetime(df["date"])
    df = df.sort_values("date").tail(days).reset_index(drop=True)
    for col in ["open", "close", "high", "low", "volume", "amount", "turnover"]:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    return df if len(df) >= 20 else None


# ─────────────────────────────────────────────
# PE / PB / 流通市值（用 stock_value_em，一次拿全）
# ─────────────────────────────────────────────
def get_pe_pb(code: str) -> dict:
    """返回 PE/PB + 流通市值/总市值/总股本，单次接口拿全。"""
    out = {
        "pe": None, "pb": None,
        "pe_hist_pct": None, "pb_hist_pct": None,
        "circ_cap": None, "total_cap": None, "total_share": None,
        "close": None,
        "date": None, "error": None,
    }
    df = _akshare_call("stock_value_em", symbol=code)
    if df is None or df.empty:
        out["error"] = "估值数据获取失败"
        return out
    try:
        col_pe   = _col(df, "PE(TTM)", "市盈率")
        col_pb   = _col(df, "市净率", "PB")
        col_circ = _col(df, "流通市值")
        col_tot  = _col(df, "总市值")
        col_ts   = _col(df, "总股本")
        col_dt   = _col(df, "数据日期", "日期")
        col_cp   = _col(df, "当日收盘价", "收盘价")
        if col_dt:
            df = df.sort_values(col_dt)

        def _series(col):
            return pd.to_numeric(df[col], errors="coerce").dropna() if col else pd.Series(dtype=float)

        def _last_pct(s: pd.Series):
            if s.empty:
                return None, None
            val = float(s.iloc[-1])
            pct = round(float((s <= val).mean()) * 100, 1) if len(s) > 30 else None
            return val, pct

        pe_s = _series(col_pe)
        pb_s = _series(col_pb)
        out["pe"], out["pe_hist_pct"] = _last_pct(pe_s)
        out["pb"], out["pb_hist_pct"] = _last_pct(pb_s)

        if col_circ and not _series(col_circ).empty:
            out["circ_cap"] = float(_series(col_circ).iloc[-1])
        if col_tot and not _series(col_tot).empty:
            out["total_cap"] = float(_series(col_tot).iloc[-1])
        if col_ts and not _series(col_ts).empty:
            out["total_share"] = float(_series(col_ts).iloc[-1])
        if col_cp and not _series(col_cp).empty:
            out["close"] = float(_series(col_cp).iloc[-1])
        if col_dt:
            out["date"] = str(df[col_dt].iloc[-1])[:10]
    except Exception as e:
        out["error"] = f"估值解析失败: {str(e)[:60]}"
    return out


# ─────────────────────────────────────────────
# ROE / 营收增速 / 净利增速 / 资产负债率
# ─────────────────────────────────────────────
def get_roe_growth(code: str) -> dict:
    out = {"roe": None, "revenue_growth": None, "profit_growth": None,
           "debt_ratio": None, "date": None, "error": None}
    try:
        import akshare as ak
        df = ak.stock_financial_analysis_indicator(symbol=code, start_year="2022")
    except Exception as e:
        out["error"] = f"财务指标获取失败: {str(e)[:60]}"
        return out
    if df is None or df.empty:
        out["error"] = "财务指标为空"
        return out
    try:
        df = df.reset_index(drop=True)
        col_roe = _col(df, "净资产收益率", "ROE")
        col_date = _col(df, "报告", "日期")
        col_rev_g = _col(df, "主营业务收入增长率", "营业收入同比", "营收增速")
        col_pro_g = _col(df, "净利润增长率", "净利润同比", "净利润增速")
        col_debt = _col(df, "资产负债率", "负债率")

        # 此接口按日期升序返回（旧的在前），需强制降序后才能取最新报告期。
        if col_date:
            df["_dt_parsed"] = pd.to_datetime(df[col_date], errors="coerce")
            df = df.sort_values("_dt_parsed", ascending=False).reset_index(drop=True)

        def _pct(col):
            """从已按日期降序的 df 里取第一个非空的数值（即最新报告期）。"""
            if not col:
                return None
            s = df[col].astype(str).str.replace("%", "").str.strip()
            v = pd.to_numeric(s, errors="coerce").dropna()
            return float(v.iloc[0]) if not v.empty else None

        out["roe"] = _pct(col_roe)
        out["revenue_growth"] = _pct(col_rev_g)
        out["profit_growth"] = _pct(col_pro_g)
        out["debt_ratio"] = _pct(col_debt)
        if col_date:
            out["date"] = str(df[col_date].iloc[0])[:10]
            # 数据新鲜度标记：> 9 个月视为过期（财报最长应是上一季度）
            try:
                latest = df["_dt_parsed"].iloc[0]
                if pd.notna(latest):
                    age_days = (datetime.now() - latest.to_pydatetime()).days
                    if age_days > 270:
                        out["error"] = f"最新报告期距今 {age_days} 天，数据可能过期"
            except Exception:
                pass
    except Exception as e:
        out["error"] = f"财务指标解析失败: {str(e)[:60]}"
    return out


# ─────────────────────────────────────────────
# 主力资金流向（EM push2his 直连）
# klines 每行 csv 格式：
#   日期,主力净流入,小单净流入,中单净流入,大单净流入,超大单净流入,
#   主力净占比,小单净占比,中单净占比,大单净占比,超大单净占比
# ─────────────────────────────────────────────
def _fund_flow_push2his(code: str, backoffs=(0, 3, 10)) -> Optional[dict]:
    """
    直连 EM push2his 主力资金日度。
    backoffs: 每次尝试前等待秒数。默认 3 轮：立即 / 3s / 10s
    总耗时上限 ~30s（含每次 10s timeout）。
    给 EM 真喘息时间，比短间隔重试 10 次有效。
    """
    import httpx
    import time as _t
    cid = 1 if code.startswith(("6", "9")) else 0
    url = ("https://push2his.eastmoney.com/api/qt/stock/fflow/daykline/get"
           "?lmt=0&klt=101"
           "&fields1=f1,f2,f3,f7"
           "&fields2=f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61"
           f"&secid={cid}.{code}")
    headers = {
        "Referer": "https://data.eastmoney.com/",
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36",
    }
    last_err = None
    for i, wait in enumerate(backoffs):
        if wait:
            _t.sleep(wait)
        try:
            with httpx.Client(timeout=10.0, headers=headers, follow_redirects=True) as client:
                resp = client.get(url)
                resp.raise_for_status()
                data = resp.json().get("data")
                if data and data.get("klines"):
                    if i > 0:
                        logger.info("push2his fund_flow %s 第 %d 轮成功（等了 %ds）", code, i+1, wait)
                    return data
                last_err = "data 字段为空"
        except Exception as e:
            last_err = e
        logger.info("push2his fund_flow %s 第 %d 轮失败: %s", code, i+1, str(last_err)[:60])
    logger.info("push2his fund_flow %s 共 %d 轮均失败，最后错误: %s",
                   code, len(backoffs), str(last_err)[:80])
    return None


def _fund_flow_sina(code: str, retries: int = 1) -> Optional[dict]:
    """
    Sina 实时资金流（vip.stock.finance.sina.com.cn）。
    返回当日累计的主力 / 超大单净流入。Sina IP 限制宽松，作为优先主源。
    """
    import httpx
    sym = ("sh" if code.startswith(("6", "9")) else "sz") + code
    url = ("http://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"
           f"MoneyFlow.ssi_ssfx_flzjtj?daima={sym}")
    headers = {"Referer": "https://finance.sina.com.cn/", "User-Agent": "Mozilla/5.0"}
    last_err = None
    for attempt in range(retries + 1):
        try:
            with httpx.Client(timeout=6.0, headers=headers, follow_redirects=True) as client:
                resp = client.get(url)
                resp.raise_for_status()
                data = resp.json()
                if not data or "netamount" not in data:
                    last_err = "Sina 返回缺少 netamount"
                    continue
                main_net = _safe_float(data.get("netamount"))            # 主力净流入（元）
                r0_in = _safe_float(data.get("r0_in")) or 0
                r0_out = _safe_float(data.get("r0_out")) or 0
                super_net = r0_in - r0_out                               # 超大单净流入
                return {
                    "main_net":  main_net,
                    "super_net": super_net,
                    "date":      datetime.now().strftime("%Y-%m-%d"),    # Sina 不返回日期，用今天
                    "name":      str(data.get("name") or "").strip(),    # 顺带名称
                    "error":     None,
                }
        except Exception as e:
            last_err = e
        if attempt < retries:
            import time as _t
            _t.sleep(1.5)
    logger.info("Sina fund_flow %s 失败: %s", code, str(last_err)[:80])
    return None


def _fund_flow_akshare_fallback(code: str) -> dict:
    """akshare 旧接口 fallback（虽然失败率高，但偶尔能成）。"""
    out = {"main_net": None, "super_net": None, "date": None, "error": None}
    market = detect_market(code)
    df = _akshare_call("stock_individual_fund_flow", stock=code, market=market)
    if df is None or df.empty:
        out["error"] = "主力资金获取失败"
        return out
    try:
        col_dt = _col(df, "日期")
        if col_dt:
            df = df.sort_values(col_dt)
        col_main = _col(df, "主力净流入-净额", "主力净额", "主力净流入")
        col_super = _col(df, "超大单净流入-净额", "超大单净额", "超大单净流入")
        if col_main:  out["main_net"]  = _safe_float(df[col_main].iloc[-1])
        if col_super: out["super_net"] = _safe_float(df[col_super].iloc[-1])
        if col_dt:    out["date"] = str(df[col_dt].iloc[-1])
    except Exception as e:
        out["error"] = f"主力资金解析失败: {str(e)[:60]}"
    return out


def get_fund_flow(code: str) -> dict:
    """
    多源 fallback：Sina → EM push2his → AkShare。
    任一成功立即返回；全部失败时回 error。
    """
    # ── 主源：Sina ──（单次调用 < 1s）
    sina = _fund_flow_sina(code)
    if sina:
        logger.debug("fund_flow %s ← Sina", code)
        return sina

    # ── 备 1：EM push2his ──（多轮长间隔重试，给 EM 喘息）
    data = _fund_flow_push2his(code)
    if data and data.get("klines"):
        try:
            latest_line = data["klines"][-1]
            parts = latest_line.split(",")
            if len(parts) >= 6:
                logger.info("fund_flow %s ← push2his（Sina 失败后兜底）", code)
                return {
                    "main_net":  _safe_float(parts[1]),
                    "super_net": _safe_float(parts[5]),
                    "date":      parts[0],
                    "error":     None,
                }
        except Exception as e:
            logger.info("push2his 解析失败 %s: %s", code, str(e)[:60])

    # ── 备 2：AkShare 旧接口 ──
    logger.info("fund_flow %s ← akshare（前两源失败）", code)
    return _fund_flow_akshare_fallback(code)


# ─────────────────────────────────────────────
# 近3月龙虎榜（用启动缓存）
# ─────────────────────────────────────────────
def get_lhb(code: str) -> dict:
    out = {"on_lhb": False, "dates": [], "last_date": None, "date": None, "error": None}
    try:
        from engine import cache
    except Exception as e:
        out["error"] = f"龙虎榜缓存模块异常: {str(e)[:60]}"
        return out
    if not cache.lhb_loaded():
        out["error"] = "龙虎榜数据缓存未就绪"
        return out
    info = cache.get_lhb_info(code)
    out["on_lhb"] = bool(info.get("on_lhb"))
    if info.get("last_date"):
        last = str(info["last_date"])[:10]
        out["dates"] = [last]
        out["last_date"] = last
        out["date"] = last        # 统一字段，前端方便取
    return out


# ─────────────────────────────────────────────
# 质押比例（用启动缓存）
# ─────────────────────────────────────────────
def get_pledge(code: str) -> dict:
    """ratio=None + no_pledge=True 表示该股不在质押名单（即无质押，0%）。"""
    out = {"ratio": None, "no_pledge": False, "date": None, "error": None}
    try:
        from engine import cache
    except Exception as e:
        out["error"] = f"质押缓存模块异常: {str(e)[:60]}"
        return out
    if not cache.pledge_loaded():
        out["error"] = "质押数据缓存未就绪"
        return out
    ratio = cache.get_pledge_ratio(code)
    if ratio is None:
        out["no_pledge"] = True   # 明确：不在质押名单 = 无质押
        return out
    out["ratio"] = ratio
    return out


# ─────────────────────────────────────────────
# 北向资金持股
# 注：单页接口 stock_hsgt_individual_em / hold_stock_em 均已坏（NoneType）。
# 切到 stock_hsgt_individual_detail_em（按日期段查机构明细），近 30 天，
# 按日期聚合 sum 持股市值得当期总北向持仓。
# 由于该接口单股 ~6s，使用 24h 内存缓存（北向数据天级别更新，足够）。
# ─────────────────────────────────────────────
import threading as _threading
_NORTHBOUND_CACHE: Dict[str, tuple] = {}    # code -> (ts, result_dict)
_NORTHBOUND_LOCK = _threading.Lock()
_NORTHBOUND_TTL = 24 * 3600   # 24 小时


def get_northbound(code: str) -> dict:
    # 24h 内存缓存
    with _NORTHBOUND_LOCK:
        cached = _NORTHBOUND_CACHE.get(code)
        if cached and (datetime.now().timestamp() - cached[0]) < _NORTHBOUND_TTL:
            return cached[1]

    out = {
        "hold_value":   None,   # 最新一日总持股市值（元，所有机构汇总）
        "hold_pct":     None,   # 最新一日持股占 A 股比例 (%)
        "change":       None,   # 已废弃
        "change_amount":None,   # 已废弃
        "date":         None,
        "stale":        False,
        "error":        None,
    }

    end = datetime.now().strftime("%Y%m%d")
    start = (datetime.now() - timedelta(days=30)).strftime("%Y%m%d")
    df = _akshare_call("stock_hsgt_individual_detail_em",
                       symbol=code, start_date=start, end_date=end)
    if df is None or df.empty:
        out["error"] = "未纳入沪深港通或近 30 天无北向持仓记录"
        with _NORTHBOUND_LOCK:
            _NORTHBOUND_CACHE[code] = (datetime.now().timestamp(), out)
        return out

    try:
        col_dt  = _col(df, "持股日期", "日期")
        col_val = _col(df, "持股市值")
        col_pct = _col(df, "持股数量占A股百分比", "持股占A股")
        if not col_dt:
            out["error"] = "缺少持股日期列"
            return out

        # 按日期聚合所有机构的持股
        df["_dt"] = df[col_dt].astype(str).str[:10]
        # 找最新一日
        latest_dt = df["_dt"].max()
        latest_rows = df[df["_dt"] == latest_dt]

        if col_val:
            out["hold_value"] = _safe_float(latest_rows[col_val].sum())
        if col_pct:
            # 占比是同一日所有机构都看同一个总占比？还是各机构合计？
            # 该接口的"占A股百分比"实际就是当日北向合计占比（每行相同），取第一行即可
            out["hold_pct"] = _safe_float(latest_rows[col_pct].iloc[0])

        out["date"] = latest_dt
        try:
            dt = datetime.strptime(latest_dt, "%Y-%m-%d")
            out["stale"] = (datetime.now() - dt).days > 7   # 7 天未更新即视为过期
        except Exception:
            pass
    except Exception as e:
        out["error"] = f"北向资金解析失败: {str(e)[:60]}"

    with _NORTHBOUND_LOCK:
        _NORTHBOUND_CACHE[code] = (datetime.now().timestamp(), out)
    return out


# ─────────────────────────────────────────────
# 融资余额（东财口径）
# ─────────────────────────────────────────────
def get_margin(code: str) -> dict:
    """
    融资余额。返回的 not_in_target=True 表示该股**不在融资融券标的范围**
    （创业板/科创板部分股票或新股没融资融券资格）—— 这不是数据获取失败。
    """
    out = {"balance": None, "change_pct": None, "date": None,
           "not_in_target": False, "error": None}
    market = detect_market(code)
    func = "stock_margin_detail_sse" if market == "sh" else "stock_margin_detail_szse"
    df = _akshare_call(func)
    if df is None or df.empty:
        out["error"] = "融资余额接口失败"
        return out
    try:
        code_col = _col(df, "股票代码", "代码")
        bal_col = _col(df, "融资余额")
        if code_col and bal_col:
            row = df[df[code_col].astype(str) == code]
            if not row.empty:
                out["balance"] = _safe_float(row.iloc[0][bal_col])
                out["date"] = datetime.now().strftime("%Y-%m-%d")
            else:
                # 接口正常，只是这只股不在融资融券名单 → 标记为正常状态
                out["not_in_target"] = True
                out["date"] = datetime.now().strftime("%Y-%m-%d")
    except Exception as e:
        out["error"] = f"融资余额解析失败: {str(e)[:60]}"
    return out


# ─────────────────────────────────────────────
# 近期新闻（最多 5 条）
# ─────────────────────────────────────────────
def get_news(code: str, limit: int = 5) -> dict:
    out = {"items": [], "error": None}
    df = _akshare_call("stock_news_em", symbol=code)
    if df is None or df.empty:
        out["error"] = "新闻获取失败"
        return out
    try:
        col_title = _col(df, "新闻标题", "标题")
        col_time  = _col(df, "发布时间", "时间")
        col_src   = _col(df, "文章来源", "来源")
        col_brief = _col(df, "新闻内容", "内容", "摘要")
        if col_title:
            for _, row in df.head(limit).iterrows():
                out["items"].append({
                    "title":  str(row.get(col_title, "")).strip(),
                    "time":   str(row.get(col_time, "")).strip()[:16] if col_time else "",
                    "source": str(row.get(col_src, "")).strip() if col_src else "",
                    "brief":  str(row.get(col_brief, "")).strip()[:120] if col_brief else "",
                })
    except Exception as e:
        out["error"] = f"新闻解析失败: {str(e)[:60]}"
    return out


# ─────────────────────────────────────────────
# 财报趋势（近 5 期同花顺财务摘要：营收/净利及同比）
# ─────────────────────────────────────────────
def get_earnings_trend(code: str, periods: int = 5) -> dict:
    out = {"trend": [], "error": None}
    df = _akshare_call("stock_financial_abstract_ths", symbol=code, indicator="按报告期")
    if df is None or df.empty:
        out["error"] = "财报数据获取失败"
        return out
    try:
        col_date = _col(df, "报告期", "日期")
        col_rev  = _col(df, "营业总收入") or _col(df, "营业收入")
        col_rev_yoy = _col(df, "营业总收入同比增长率") or _col(df, "营收同比")
        col_pro  = _col(df, "净利润")
        col_pro_yoy = _col(df, "净利润同比增长率")
        col_roe  = _col(df, "净资产收益率")
        if col_date:
            df = df.sort_values(col_date, ascending=False)
        rows = df.head(periods)
        for _, r in rows.iterrows():
            out["trend"].append({
                "period":     str(r.get(col_date, "")) if col_date else "",
                "revenue":    str(r.get(col_rev, "")) if col_rev else "",
                "revenue_yoy":str(r.get(col_rev_yoy, "")) if col_rev_yoy else "",
                "profit":     str(r.get(col_pro, "")) if col_pro else "",
                "profit_yoy": str(r.get(col_pro_yoy, "")) if col_pro_yoy else "",
                "roe":        str(r.get(col_roe, "")) if col_roe else "",
            })
        # 倒序成时间正序更易读
        out["trend"].reverse()
    except Exception as e:
        out["error"] = f"财报解析失败: {str(e)[:60]}"
    return out


# ─────────────────────────────────────────────
# 机构评级（近期最多 5 条买入/增持/中性等）
# ─────────────────────────────────────────────
def get_institute_rating(code: str, limit: int = 5) -> dict:
    out = {
        "items": [], "consensus": None,
        "target_avg": None,   # 一致目标价均值（元）
        "target_count": 0,    # 给出目标价的研报数
        "target_max": None,   # 最高目标价
        "target_min": None,   # 最低目标价
        "error": None,
    }
    try:
        import akshare as ak
        df = ak.stock_institute_recommend_detail(symbol=code)
    except Exception as e:
        out["error"] = f"机构评级获取失败: {str(e)[:60]}"
        return out
    if df is None or df.empty:
        out["error"] = "暂无机构评级"
        return out
    try:
        # 已是单股结果，按日期降序取 limit 条
        col_date = _col(df, "评级日期", "日期")
        col_rate = _col(df, "最新评级", "评级")
        col_inst = _col(df, "评级机构", "机构")
        col_tgt  = _col(df, "目标价")
        col_ana  = _col(df, "分析师")
        if col_date:
            df = df.sort_values(col_date, ascending=False)
        for _, r in df.head(limit).iterrows():
            out["items"].append({
                "date":      str(r.get(col_date, ""))[:10] if col_date else "",
                "rating":    str(r.get(col_rate, "")) if col_rate else "",
                "institute": str(r.get(col_inst, "")) if col_inst else "",
                "target":    str(r.get(col_tgt, ""))  if col_tgt else "",
                "analyst":   str(r.get(col_ana, ""))  if col_ana else "",
            })
        # 一致预期（近 30 条评级的多空汇总）
        if col_rate:
            recent = df.head(30)[col_rate].astype(str)
            bullish = recent.str.contains("买入|增持", regex=True, na=False).sum()
            neutral = recent.str.contains("中性|持有", regex=True, na=False).sum()
            bearish = recent.str.contains("减持|卖出|回避", regex=True, na=False).sum()
            out["consensus"] = {
                "bullish": int(bullish),
                "neutral": int(neutral),
                "bearish": int(bearish),
                "total":   int(bullish + neutral + bearish),
            }
        # 一致目标价（近 30 条研报的目标价均值/max/min）
        if col_tgt:
            targets = pd.to_numeric(
                df.head(30)[col_tgt].astype(str).str.replace(",", "").str.strip(),
                errors="coerce"
            ).dropna()
            # 过滤异常值：大于 0 且小于 10000 元
            targets = targets[(targets > 0) & (targets < 10000)]
            if not targets.empty:
                out["target_avg"]   = float(targets.mean())
                out["target_max"]   = float(targets.max())
                out["target_min"]   = float(targets.min())
                out["target_count"] = int(len(targets))
    except Exception as e:
        out["error"] = f"机构评级解析失败: {str(e)[:60]}"
    return out


# ─────────────────────────────────────────────
# 行业 PE 截面（cninfo 巨潮接口）
# 接口：ak.stock_industry_pe_ratio_cninfo(symbol="证监会行业分类", date="YYYYMMDD")
# 一次拿全市场所有行业，返回 ~120 行 × 12 列
# 数据日期 = 当天；每日截面落盘缓存
# ─────────────────────────────────────────────
from pathlib import Path as _Path
import json
_INDUSTRY_PE_CACHE_FILE = _Path(__file__).resolve().parent.parent / ".cache" / "industry_pe.json"
_INDUSTRY_PE_MEM: Dict[str, Any] = {}
_INDUSTRY_PE_LOCK = _threading.Lock()


def _load_industry_pe_disk() -> Optional[dict]:
    """读 industry_pe.json：{date, rows: [...]}；2 个工作日内的数据视为新鲜。"""
    if not _INDUSTRY_PE_CACHE_FILE.exists():
        return None
    try:
        with open(_INDUSTRY_PE_CACHE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        date_str = data.get("date") or ""
        if date_str:
            try:
                dt = datetime.strptime(date_str, "%Y-%m-%d")
                if (datetime.now() - dt).days <= 2:
                    return data
            except ValueError:
                pass
    except Exception:
        pass
    return None


def _save_industry_pe_disk(data: dict) -> None:
    try:
        tmp = _INDUSTRY_PE_CACHE_FILE.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
        tmp.replace(_INDUSTRY_PE_CACHE_FILE)
    except Exception as e:
        logger.warning("industry_pe 写盘失败: %s", e)


def _fetch_industry_pe_table() -> Optional[dict]:
    """拉当日所有证监会行业的 PE，落盘并返回。
    cninfo 每日截面在当天收盘前可能未发布（报错 Length mismatch），
    自动回退到最近 5 个工作日。
    """
    import akshare as ak
    df = None
    used_date = None
    for back in range(0, 5):
        d = (datetime.now() - timedelta(days=back)).strftime("%Y%m%d")
        try:
            cand = ak.stock_industry_pe_ratio_cninfo(symbol="证监会行业分类", date=d)
            if cand is not None and not cand.empty:
                df = cand
                used_date = d
                break
        except Exception as e:
            logger.debug("cninfo industry_pe %s 跳过: %s", d, str(e)[:60])
    if df is None or df.empty:
        return None
    try:
        rows = []
        for _, r in df.iterrows():
            name = str(r.get("行业名称", "")).strip()
            if not name:
                continue
            try:
                pe_w = float(r.get("静态市盈率-加权平均") or 0)
                pe_m = float(r.get("静态市盈率-中位数") or 0)
            except (TypeError, ValueError):
                continue
            # NaN-safe 数值转换
            level_raw = r.get("行业层级")
            try:
                level_v = float(level_raw) if level_raw == level_raw else 0  # NaN != NaN
            except (TypeError, ValueError):
                level_v = 0
            n_raw = r.get("公司数量")
            try:
                n_v = int(n_raw) if n_raw == n_raw else 0
            except (TypeError, ValueError):
                n_v = 0
            rows.append({
                "code":        str(r.get("行业编码", "")),
                "level":       level_v,
                "name":        name,
                "n_companies": n_v,
                "pe_weighted": pe_w,
                "pe_median":   pe_m,
            })
        if not rows:
            return None
        # 用实际拿到数据的那天作为缓存日期（避免昨天数据被当今天用）
        actual_date = (used_date[:4] + "-" + used_date[4:6] + "-" + used_date[6:]) if used_date else datetime.now().strftime("%Y-%m-%d")
        data = {"date": actual_date, "rows": rows}
        _save_industry_pe_disk(data)
        return data
    except Exception as e:
        logger.warning("industry_pe 拉取失败: %s", e)
        return None


def _get_industry_pe_table() -> Optional[dict]:
    """获取当日行业 PE 表，优先用磁盘 / 内存缓存。"""
    with _INDUSTRY_PE_LOCK:
        cached_mem = _INDUSTRY_PE_MEM.get("data")
        if cached_mem and cached_mem.get("date") == datetime.now().strftime("%Y-%m-%d"):
            return cached_mem
        disk = _load_industry_pe_disk()
        if disk:
            _INDUSTRY_PE_MEM["data"] = disk
            return disk
        # 拉网络
        fresh = _fetch_industry_pe_table()
        if fresh:
            _INDUSTRY_PE_MEM["data"] = fresh
        return fresh


def get_industry_pe_compare(code: str, pe_current: Optional[float],
                              industry_name: Optional[str]) -> dict:
    """
    基于已有的个股 PE 和行业归属，对比行业 PE 中位数。
    返回 {ind_pe_median, ind_pe_weighted, ind_companies, vs_median_ratio, vs_median_pct, error}
    vs_median_ratio: 个股 PE / 行业中位 PE
    """
    out = {
        "ind_name": None, "ind_pe_median": None, "ind_pe_weighted": None,
        "ind_companies": None, "vs_median_ratio": None, "vs_median_pct": None,
        "error": None,
    }
    if not pe_current or pe_current <= 0:
        out["error"] = "个股 PE 缺失或非正"
        return out
    if not industry_name:
        out["error"] = "行业归属未知"
        return out

    table = _get_industry_pe_table()
    if not table or not table.get("rows"):
        out["error"] = "行业 PE 数据未就绪"
        return out

    # 优先匹配 industry 字段的"最后一段"（去掉"制造业-"前缀）
    industry_short = industry_name.split("-")[-1].strip()
    rows = table["rows"]
    # 二级行业（层级=2）优先；level=1 兜底
    best = None
    for r in rows:
        if r["level"] == 2 and r["name"] == industry_short:
            best = r; break
    if not best:
        # 模糊匹配
        for r in rows:
            if r["level"] == 2 and (industry_short in r["name"] or r["name"] in industry_short):
                best = r; break
    if not best:
        # 一级兜底（"制造业"）
        head = industry_name.split("-")[0].strip()
        for r in rows:
            if r["level"] == 1 and r["name"] == head:
                best = r; break

    if not best or not best.get("pe_median"):
        out["error"] = f"未匹配到行业 PE：{industry_short}"
        return out

    out["ind_name"] = best["name"]
    out["ind_pe_median"] = best["pe_median"]
    out["ind_pe_weighted"] = best["pe_weighted"]
    out["ind_companies"] = best["n_companies"]
    out["vs_median_ratio"] = pe_current / best["pe_median"]
    out["vs_median_pct"] = (out["vs_median_ratio"] - 1.0) * 100   # +20% 即比行业中位贵 20%
    return out


# ─────────────────────────────────────────────
# 商誉 / 净资产占比（EM emweb F10 资产负债表）
# URL 大小写敏感：必须 ZcfzbAjaxNew（Z 大写），小写返回空。
# 字段：GOODWILL（商誉）/ TOTAL_PARENT_EQUITY（归母净资产，注意不是 EQUITY_BALANCE）
# ─────────────────────────────────────────────
_GOODWILL_CACHE: Dict[str, tuple] = {}    # code -> (ts, dict)
_GOODWILL_LOCK = _threading.Lock()
_GOODWILL_TTL = 7 * 24 * 3600   # 商誉变化按季度，缓存 7 天


def _latest_quarter_end_str() -> str:
    """返回最近一个已披露的季末日期（YYYY-MM-DD）。"""
    today = datetime.now()
    # 季报披露窗口：Q1 在 4 月底前；Q2 在 8 月底前；Q3 在 10 月底前；年报在次年 4 月底
    # 取上一个季末
    y, m = today.year, today.month
    quarter_month = (m - 1) // 3 * 3
    if quarter_month == 0:
        y -= 1
        quarter_month = 12
    last_day = {3: 31, 6: 30, 9: 30, 12: 31}[quarter_month]
    return f"{y}-{quarter_month:02d}-{last_day:02d}"


def get_goodwill_ratio(code: str) -> dict:
    """
    返回 {goodwill, parent_equity, ratio, date, error}
    ratio: 商誉 / 归母净资产（0-1 之间）。> 0.30 是高商誉减值风险。
    """
    with _GOODWILL_LOCK:
        cached = _GOODWILL_CACHE.get(code)
        if cached and (datetime.now().timestamp() - cached[0]) < _GOODWILL_TTL:
            return cached[1]

    out = {"goodwill": None, "parent_equity": None, "ratio": None,
           "date": None, "error": None}
    import httpx

    pre = "SH" if code.startswith(("6", "9")) else "SZ"
    headers = {
        "Referer": "https://emweb.securities.eastmoney.com/PC_HSF10/FinanceAnalysis/Index",
        "User-Agent": "Mozilla/5.0",
    }
    # 试最近 4 个季末日期，直到拿到非空数据
    candidate_dates = []
    today = datetime.now()
    y, m = today.year, today.month
    qm = (m - 1) // 3 * 3
    if qm == 0:
        y -= 1; qm = 12
    for _ in range(4):
        last_day = {3: 31, 6: 30, 9: 30, 12: 31}[qm]
        candidate_dates.append(f"{y}-{qm:02d}-{last_day:02d}")
        if qm == 3:
            y -= 1; qm = 12
        else:
            qm -= 3

    try:
        with httpx.Client(timeout=8.0, headers=headers, follow_redirects=True) as cli:
            for date_str in candidate_dates:
                url = ("https://emweb.securities.eastmoney.com/PC_HSF10/NewFinanceAnalysis/ZcfzbAjaxNew"
                       f"?companyType=4&reportDateType=0&reportType=1"
                       f"&code={pre}{code}&dates={date_str}")
                r = cli.get(url)
                try:
                    d = r.json()
                except Exception:
                    continue
                data = d.get("data") or []
                if not data:
                    continue
                row = data[0]
                pe = row.get("TOTAL_PARENT_EQUITY") or row.get("TOTAL_EQUITY")
                gw = row.get("GOODWILL")
                if pe and pe > 0:
                    out["parent_equity"] = float(pe)
                    out["goodwill"] = float(gw) if gw else 0.0
                    out["ratio"] = out["goodwill"] / out["parent_equity"]
                    out["date"] = str(row.get("REPORT_DATE", ""))[:10] or date_str
                    break
            else:
                out["error"] = "近 4 季均无资产负债表数据"
    except Exception as e:
        out["error"] = f"商誉数据获取失败: {str(e)[:60]}"

    with _GOODWILL_LOCK:
        _GOODWILL_CACHE[code] = (datetime.now().timestamp(), out)
    return out


# ─────────────────────────────────────────────
# 行业归属 + 产业链位置
# 数据源：EM emweb F10 CompanySurvey
# 返回 {industry, business_scope, chain_position}，含 24h 内存缓存
# ─────────────────────────────────────────────
import threading as _ind_threading
_INDUSTRY_CACHE: Dict[str, tuple] = {}    # code -> (ts, dict)
_INDUSTRY_LOCK = _ind_threading.Lock()
_INDUSTRY_TTL = 7 * 24 * 3600   # 行业归属变化慢，缓存 7 天


def _classify_chain_position(industry: str) -> str:
    """
    根据 CSRC 行业名称粗分类上/中/下游。
    上游：原料、采掘、能源、农林牧渔（提供基础物料）
    中游：制造、加工、零部件（半成品 → 成品）
    下游：零售、服务、消费品（直接面向终端用户）
    """
    if not industry:
        return "unknown"
    text = industry
    # 上游：原料 / 能源 / 矿物 / 农林
    if any(k in text for k in [
        "采矿", "采选", "采掘", "石油", "天然气", "煤炭",
        "黑色金属", "有色金属", "矿物", "非金属", "钢铁",
        "农业", "林业", "畜牧", "渔业", "农林牧渔",
        "电力", "热力", "燃气", "水的生产",
    ]):
        return "upstream"
    # 下游：零售/服务/消费 — 优先于"制造业"判定
    if any(k in text for k in [
        "零售", "批发", "商业", "贸易", "电子商务",
        "餐饮", "住宿", "旅游", "文化", "传媒", "广播", "影视",
        "教育", "卫生", "医疗", "社会工作",
        "金融", "银行", "保险", "证券",
        "房地产", "建筑装饰", "物业",
        "互联网", "软件", "信息技术服务",
        "交通运输", "仓储", "邮政",
        "租赁", "商务服务",
    ]):
        return "downstream"
    # 中游：制造业（除非已落到其它分类）
    if any(k in text for k in ["制造", "加工", "建筑", "建材"]):
        return "midstream"
    return "unknown"


def _detect_fund_type(code: str) -> Optional[str]:
    """ETF / LOF / 封基 识别。返回类型名（如 "ETF"），否则 None。"""
    c = str(code).zfill(6)
    # 沪市基金
    if c[:3] in {"510", "511", "512", "513", "515", "516", "518"}:
        return "ETF"
    if c.startswith("588"):
        return "ETF"            # 科创板 ETF
    if c.startswith("501"):
        return "LOF"
    # 深市基金
    if c.startswith("159"):
        return "ETF"
    if c[:3] in {"160", "161", "162", "163", "164", "166", "167", "168", "169"}:
        return "LOF"
    if c[:3] in {"184", "500"}:
        return "封基"
    return None


def get_industry_info(code: str) -> dict:
    """
    返回 {industry, business_scope, chain_position, chain_label, error}
    """
    # 缓存
    with _INDUSTRY_LOCK:
        cached = _INDUSTRY_CACHE.get(code)
        if cached and (datetime.now().timestamp() - cached[0]) < _INDUSTRY_TTL:
            return cached[1]

    # 早期识别：ETF / LOF / 封基 没有传统行业概念
    fund_type = _detect_fund_type(code)
    if fund_type:
        out = {
            "industry": fund_type,
            "business_scope": None,
            "chain_position": "fund",
            "chain_label": "基金/ETF",
            "error": None,
        }
        with _INDUSTRY_LOCK:
            _INDUSTRY_CACHE[code] = (datetime.now().timestamp(), out)
        return out

    out = {
        "industry": None,
        "business_scope": None,
        "chain_position": "unknown",
        "chain_label": "未分类",
        "error": None,
    }
    import httpx
    pre = "SH" if code.startswith(("6", "9")) else "SZ"
    url = (f"https://emweb.securities.eastmoney.com/PC_HSF10/CompanySurvey/PageAjax"
           f"?code={pre}{code}")
    headers = {
        "Referer": "https://emweb.securities.eastmoney.com/",
        "User-Agent": "Mozilla/5.0",
    }
    try:
        with httpx.Client(timeout=6.0, headers=headers, follow_redirects=True) as cli:
            r = cli.get(url)
            r.raise_for_status()
            d = r.json()
        jbzl = (d.get("jbzl") or [])
        if jbzl:
            row = jbzl[0]
            out["industry"] = (row.get("INDUSTRYCSRC1") or "").strip() or None
            scope = (row.get("BUSINESS_SCOPE") or "").strip()
            out["business_scope"] = scope[:160] if scope else None
        out["chain_position"] = _classify_chain_position(out["industry"] or "")
        out["chain_label"] = {
            "upstream":   "上游 (原料/能源)",
            "midstream":  "中游 (制造/加工)",
            "downstream": "下游 (消费/服务)",
            "unknown":    "未分类",
        }[out["chain_position"]]
    except Exception as e:
        out["error"] = f"行业归属获取失败: {str(e)[:60]}"

    with _INDUSTRY_LOCK:
        _INDUSTRY_CACHE[code] = (datetime.now().timestamp(), out)
    return out


# ─────────────────────────────────────────────
# 催化剂事件（近 30 天）
# 数据源：EM 个股公告 JSON 接口（直连）
# 用于深度模式上下文，按关键词分类公告类型
# ─────────────────────────────────────────────
_CATALYST_KEYWORDS = {
    "earnings":   ["业绩预告", "业绩快报", "年度报告", "季度报告", "中期报告"],
    "shareholding": ["增持", "减持", "回购", "股份变动"],
    "operations": ["重大合同", "中标", "签订", "战略合作", "投资协议",
                    "对外投资", "并购", "重大资产重组", "新项目"],
    "personnel":  ["高管", "董事", "辞职", "聘任", "任命"],
    "dividend":   ["分红", "送转", "派息", "利润分配"],
    "warning":    ["风险提示", "ST", "停牌", "退市", "处罚", "立案", "诉讼"],
}


def _classify_catalyst(title: str, raw_type: str = "") -> str:
    """根据标题和原始类型识别催化剂类别。"""
    blob = (title or "") + " " + (raw_type or "")
    for cat, keys in _CATALYST_KEYWORDS.items():
        for k in keys:
            if k in blob:
                return cat
    return "other"


def get_catalysts(code: str, days: int = 30, limit: int = 20) -> dict:
    """
    直连 EM 公告接口，返回近 N 天的公告列表（含分类）。
    返回字段：
      items: [{date, title, type(原类型), category(我们分类)}]
      counts: {earnings: 3, shareholding: 2, ...}
    """
    import httpx, json
    from datetime import datetime as _dt, timedelta as _td
    out = {"items": [], "counts": {}, "error": None}
    url = ("https://np-anotice-stock.eastmoney.com/api/security/ann"
           f"?cb=jQuery_&sr=-1&page_size={limit}&page_index=1"
           f"&ann_type=A&client_source=web&stock_list={code}&f_node=0&s_node=0")
    headers = {"Referer": "https://data.eastmoney.com/", "User-Agent": "Mozilla/5.0"}

    try:
        with httpx.Client(timeout=8.0, headers=headers, follow_redirects=True) as client:
            r = client.get(url)
            r.raise_for_status()
            txt = r.text
            # 去掉 jQuery_ 回调包装
            start = txt.find("(")
            end = txt.rfind(")")
            if start < 0 or end < 0:
                out["error"] = "EM 公告响应格式异常"
                return out
            data = json.loads(txt[start+1:end])
    except Exception as e:
        out["error"] = f"公告获取失败: {str(e)[:80]}"
        return out

    payload = data.get("data") or {}
    items = payload.get("list") or []
    if not items:
        return out

    cutoff = _dt.now() - _td(days=days)
    for it in items:
        try:
            date_str = str(it.get("notice_date", ""))[:10]
            dt = _dt.strptime(date_str, "%Y-%m-%d")
            if dt < cutoff:
                continue
        except (TypeError, ValueError):
            continue
        title = str(it.get("title", "")).strip()
        # 类型从 columns 取
        raw_type = ""
        cols = it.get("columns") or []
        if cols and isinstance(cols, list):
            raw_type = str(cols[0].get("column_name", "")) if isinstance(cols[0], dict) else ""
        category = _classify_catalyst(title, raw_type)
        out["items"].append({
            "date":     date_str,
            "title":    title,
            "type":     raw_type,
            "category": category,
        })
    # 按类别计数
    for it in out["items"]:
        out["counts"][it["category"]] = out["counts"].get(it["category"], 0) + 1
    return out


# ─────────────────────────────────────────────
# 技术指标计算（从历史数据自算）
# ─────────────────────────────────────────────
def calc_technicals(df: pd.DataFrame, circ_cap: Optional[float] = None) -> dict:
    """
    输入标准化历史 DataFrame，输出各技术指标。
    circ_cap: 流通市值（元）。腾讯源没有 turnover 字段，传入后自算 = volume × 100 / (circ_cap / close)
    """
    out: Dict[str, Any] = {}
    close = df["close"].dropna()
    if len(close) < 20:
        return {}
    # 数据日期：最新 K 线的日期
    if "date" in df.columns:
        try:
            out["date"] = str(pd.to_datetime(df["date"].iloc[-1]).date())
        except Exception:
            out["date"] = str(df["date"].iloc[-1])[:10]

    out["ma5"]  = float(close.rolling(5).mean().iloc[-1])
    out["ma20"] = float(close.rolling(20).mean().iloc[-1])
    out["ma60"] = float(close.rolling(min(60, len(close))).mean().iloc[-1])
    out["price"] = float(close.iloc[-1])

    # MACD (12, 26, 9)
    exp12 = close.ewm(span=12, adjust=False).mean()
    exp26 = close.ewm(span=26, adjust=False).mean()
    dif = exp12 - exp26
    dea = dif.ewm(span=9, adjust=False).mean()
    out["dif"]  = float(dif.iloc[-1])
    out["dea"]  = float(dea.iloc[-1])
    out["macd"] = float(2 * (dif - dea).iloc[-1])

    # RSI (14)
    delta = close.diff()
    gain = delta.where(delta > 0, 0.0)
    loss = -delta.where(delta < 0, 0.0)
    avg_gain = gain.rolling(14).mean()
    avg_loss = loss.rolling(14).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    rsi = 100 - 100 / (1 + rs)
    out["rsi"] = float(rsi.iloc[-1]) if not np.isnan(rsi.iloc[-1]) else None

    # 近60日涨跌幅
    lookback = min(60, len(close) - 1)
    out["return_60d"] = round(
        (float(close.iloc[-1]) - float(close.iloc[-lookback - 1]))
        / float(close.iloc[-lookback - 1]) * 100, 2
    ) if lookback > 0 else None

    # 近60日日均成交额（万元）
    if "amount" in df.columns:
        amt = pd.to_numeric(df["amount"], errors="coerce").dropna().tail(60)
        out["daily_amount_wan"] = float(amt.mean()) / 10000 if not amt.empty else None
    else:
        out["daily_amount_wan"] = None

    # 换手率（近60日均值，%）
    if "turnover" in df.columns:
        tr = pd.to_numeric(df["turnover"], errors="coerce").dropna().tail(60)
        out["avg_turnover"] = float(tr.mean()) if not tr.empty else None
    elif circ_cap and "volume" in df.columns:
        # 自算：turnover = volume(手) × 100 / 流通股本，× 100 转为 %
        # 流通股本 = 流通市值 / 收盘价 = circ_cap / close
        vol60 = pd.to_numeric(df["volume"], errors="coerce").dropna().tail(60)
        close60 = close.tail(60)
        n = min(len(vol60), len(close60))
        if n > 0:
            shares_circ = circ_cap / close60.tail(n).values   # 流通股数序列
            turnover_pct = vol60.tail(n).values * 100 / shares_circ * 100
            out["avg_turnover"] = float(pd.Series(turnover_pct).mean())
        else:
            out["avg_turnover"] = None
    else:
        out["avg_turnover"] = None

    # 60日收益率标准差（用于风险加权）
    returns = close.pct_change().dropna().tail(60)
    out["std60"] = float(returns.std()) if len(returns) >= 10 else None

    return out
