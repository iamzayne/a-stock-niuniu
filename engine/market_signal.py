"""
大盘宏观信号 → 仓位系数。

逻辑：
  1. 拉沪深 300 PE 历史（10 年），算当前 PE 在历史里的分位
  2. 拉上证指数 K 线，算 RSI(14)
  3. 综合两个信号给一个 0.10 - 0.95 的系数（代表"建议总仓比例上限"）

数据源：
  - PE 历史：akshare.stock_index_pe_lg(symbol="沪深300") — ~7s 拉取，落盘缓存
  - K 线：_hist_tencent("sh000001") — ~2s，无需缓存

锚点 TTL：每个交易日 17:30 之后重新拉取（与 LHB 缓存同步）
"""
import json
import logging
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

_CACHE_DIR = Path(__file__).resolve().parent.parent / ".cache"
_CACHE_DIR.mkdir(exist_ok=True)
_PE_CACHE_PATH = _CACHE_DIR / "market_pe_hs300.json"


def _last_trading_close_anchor() -> datetime:
    """与 lhb 同步：最近一个交易日 17:30（周末跳回周五）。"""
    now = datetime.now()
    candidate = now.replace(hour=17, minute=30, second=0, microsecond=0)
    if now < candidate:
        candidate -= timedelta(days=1)
    while candidate.weekday() >= 5:
        candidate -= timedelta(days=1)
    return candidate


def _load_pe_from_disk() -> Optional[list]:
    """读盘 PE 历史；过期返回 None。"""
    if not _PE_CACHE_PATH.exists():
        return None
    mtime = datetime.fromtimestamp(_PE_CACHE_PATH.stat().st_mtime)
    if mtime < _last_trading_close_anchor():
        logger.info("market_pe 磁盘缓存已过期（写入 %s），重拉",
                    mtime.strftime("%Y-%m-%d %H:%M"))
        return None
    try:
        with open(_PE_CACHE_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        logger.info("market_pe 磁盘缓存命中：%d 条（写入于 %s）",
                    len(data), mtime.strftime("%Y-%m-%d %H:%M"))
        return data
    except Exception as e:
        logger.warning("market_pe 读盘失败: %s", e)
        return None


def _save_pe_to_disk(rows: list) -> None:
    try:
        tmp = _PE_CACHE_PATH.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(rows, f, ensure_ascii=False, separators=(",", ":"))
        tmp.replace(_PE_CACHE_PATH)
        logger.info("market_pe 磁盘缓存已写入 %d 条", len(rows))
    except Exception as e:
        logger.warning("market_pe 写盘失败: %s", e)


def _fetch_hs300_pe_history() -> Optional[list]:
    """
    拉沪深 300 PE 历史（akshare），格式化为 [{date, pe_ttm}]。
    使用"滚动市盈率"列（PE-TTM），更反映当前估值。
    """
    try:
        import akshare as ak
        df = ak.stock_index_pe_lg(symbol="沪深300")
        if df is None or df.empty:
            return None
        col_dt = "日期" if "日期" in df.columns else df.columns[0]
        col_pe = None
        for c in ("滚动市盈率", "静态市盈率"):
            if c in df.columns:
                col_pe = c
                break
        if not col_pe:
            return None
        rows = []
        for _, r in df.iterrows():
            try:
                pe = float(r[col_pe])
                if pe > 0 and pe < 200:   # 过滤异常
                    rows.append({"date": str(r[col_dt])[:10], "pe": pe})
            except (TypeError, ValueError):
                continue
        return rows
    except Exception as e:
        logger.warning("fetch_hs300_pe 失败: %s", e)
        return None


def _calc_rsi(closes: list, period: int = 14) -> Optional[float]:
    """标准 RSI(14)。"""
    if len(closes) < period + 1:
        return None
    gains, losses = 0.0, 0.0
    for i in range(1, period + 1):
        delta = closes[i] - closes[i - 1]
        if delta > 0:
            gains += delta
        else:
            losses += -delta
    avg_gain = gains / period
    avg_loss = losses / period
    for i in range(period + 1, len(closes)):
        delta = closes[i] - closes[i - 1]
        gain = delta if delta > 0 else 0
        loss = -delta if delta < 0 else 0
        avg_gain = (avg_gain * (period - 1) + gain) / period
        avg_loss = (avg_loss * (period - 1) + loss) / period
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return 100.0 - 100.0 / (1.0 + rs)


def _fetch_sh_index_rsi() -> Optional[float]:
    """拉上证指数 K 线算 RSI(14)。"""
    try:
        from engine.data_fetcher import _hist_tencent
        df = _hist_tencent("000001", count=60)   # 实际是 sh000001（detect_market 会处理）
        # _hist_tencent 接受去掉前缀的代码
        if df is None or df.empty:
            # detect_market 不识别 000001（深交所 0 开头），手动构造
            import httpx
            r = httpx.get(
                "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=sh000001,day,,,60,qfq",
                timeout=8.0, follow_redirects=True,
            )
            r.raise_for_status()
            d = r.json().get("data", {}).get("sh000001", {})
            buf = d.get("day") or d.get("qfqday")
            if not buf:
                return None
            closes = [float(row[2]) for row in buf]   # row[2] = 收盘
        else:
            closes = df["close"].tolist()
        return _calc_rsi(closes)
    except Exception as e:
        logger.warning("fetch_sh_rsi 失败: %s", e)
        return None


def _percentile_rank(value: float, series: list) -> Optional[float]:
    """value 在 series 中的百分位（0-100）。"""
    if not series:
        return None
    n = sum(1 for v in series if v <= value)
    return round(n / len(series) * 100, 1)


# ─────────────────────────────────────────────
# 系数表：基础底仓系数（PE 分位） + RSI 修正
# ─────────────────────────────────────────────
def _base_coef_from_pe_pct(pct: float) -> float:
    if pct < 30:  return 0.90
    if pct < 50:  return 0.70
    if pct < 70:  return 0.55
    if pct < 85:  return 0.40
    return 0.25


def _rsi_adjust(rsi: float) -> float:
    if rsi < 30:  return +0.10   # 超卖加仓
    if rsi > 70:  return -0.10   # 超买减仓
    return 0.0


# ─────────────────────────────────────────────
# 对外入口
# ─────────────────────────────────────────────
def get_market_signal() -> Dict[str, Any]:
    """
    返回大盘信号 dict：
      {
        coef:        0.10 ~ 0.95  最终建议总仓系数
        pe_current:  当前 PE-TTM
        pe_pct:      历史分位 0-100
        rsi:         RSI(14)
        base_coef:   PE 分位决定的基础系数
        rsi_adj:     RSI 修正项
        verdict:     一句话判断（如"市场中性偏贵，建议中档"）
        data_date:   数据日期
        error:       None / 错误描述
      }
    """
    out = {
        "coef": 0.55, "pe_current": None, "pe_pct": None, "rsi": None,
        "base_coef": 0.55, "rsi_adj": 0.0,
        "verdict": "", "data_date": None, "error": None,
    }

    # 1) PE 历史（先读盘，过期再拉）
    pe_rows = _load_pe_from_disk()
    if not pe_rows:
        pe_rows = _fetch_hs300_pe_history()
        if pe_rows and len(pe_rows) > 500:
            _save_pe_to_disk(pe_rows)

    if pe_rows:
        pe_rows = sorted(pe_rows, key=lambda r: r["date"])
        latest = pe_rows[-1]
        pe_current = latest["pe"]
        out["pe_current"] = round(pe_current, 2)
        out["data_date"] = latest["date"]
        # 历史用近 10 年（约 2500 个交易日）算分位，对极端长尾不敏感
        recent = pe_rows[-2500:]
        pe_series = [r["pe"] for r in recent]
        pct = _percentile_rank(pe_current, pe_series)
        out["pe_pct"] = pct
        base = _base_coef_from_pe_pct(pct or 50.0)
        out["base_coef"] = base
    else:
        out["error"] = "沪深 300 PE 数据获取失败，使用默认系数 0.55"
        base = 0.55

    # 2) RSI（实时算）
    rsi = _fetch_sh_index_rsi()
    if rsi is not None:
        out["rsi"] = round(rsi, 1)
        adj = _rsi_adjust(rsi)
        out["rsi_adj"] = adj
        coef = max(0.10, min(0.95, base + adj))
    else:
        coef = base
    out["coef"] = round(coef, 2)

    # 3) 一句话判断
    verdict_parts = []
    if out["pe_pct"] is not None:
        if out["pe_pct"] < 30:
            verdict_parts.append("大盘估值偏低")
        elif out["pe_pct"] < 70:
            verdict_parts.append("大盘估值中性")
        else:
            verdict_parts.append("大盘估值偏高")
    if rsi is not None:
        if rsi < 30:
            verdict_parts.append("情绪超卖")
        elif rsi > 70:
            verdict_parts.append("情绪超买")
    if out["coef"] >= 0.75:
        verdict_parts.append("建议偏重仓位")
    elif out["coef"] >= 0.50:
        verdict_parts.append("建议中性仓位")
    else:
        verdict_parts.append("建议偏轻仓位")
    out["verdict"] = "，".join(verdict_parts) + "。"

    return out
