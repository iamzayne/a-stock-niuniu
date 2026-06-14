"""
启动时预加载的全市场缓存：
  - 股票名称（沪+深+京 三大板块 code→name）
  - 最近一期质押比例（季末数据，2000+ 条）
  - 近 3 月龙虎榜
启动后所有诊断请求都用内存查询，无需再请求外部接口。

磁盘持久化：缓存落到 `.cache/{name}.json`，TTL 内启动直接读盘，跳过网络。
"""
import json
import logging
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, Optional

logger = logging.getLogger(__name__)

# 全局缓存（线程安全：单写多读，启动后只读）
_NAME_CACHE: Dict[str, str] = {}
_PLEDGE_CACHE: Dict[str, float] = {}   # code -> 质押比例 (0~1)
_LHB_CACHE: Dict[str, dict] = {}        # code -> {"on_lhb": True, "last_date": "..."}
_CACHE_LOCK = threading.Lock()
_CACHE_LOADED = {"names": False, "pledge": False, "lhb": False}

# ── 磁盘持久化 ──
_CACHE_DIR = Path(__file__).resolve().parent.parent / ".cache"
_CACHE_DIR.mkdir(exist_ok=True)


def _disk_path(name: str) -> Path:
    return _CACHE_DIR / f"{name}.json"


def _last_refresh_anchor(name: str, now: Optional[datetime] = None) -> datetime:
    """
    返回"距今最近一次该缓存的实际更新时刻"——所有早于这个时刻写入的磁盘缓存视为过期。
    锚点对齐真实数据源的更新节奏，而不是固定的 X 小时倒计时。
    """
    now = now or datetime.now()

    if name == "lhb":
        # 龙虎榜：每交易日 17:30 盘后披露；周六日不交易。
        # 取"距今最近一个交易日的 17:30"作为锚点。
        candidate = now.replace(hour=17, minute=30, second=0, microsecond=0)
        if now < candidate:
            candidate -= timedelta(days=1)
        # 若落到周末，往前回退到周五
        while candidate.weekday() >= 5:   # Sat=5, Sun=6
            candidate -= timedelta(days=1)
        return candidate

    if name == "names":
        # 名称：新股周内任一交易日上市；以本周一 09:00 作为锚点足够新鲜
        # 若今天是周一且还没到 09:00，则用上周一 09:00
        weekday = now.weekday()                 # Mon=0 .. Sun=6
        this_monday = (now - timedelta(days=weekday)).replace(
            hour=9, minute=0, second=0, microsecond=0)
        if now < this_monday:
            this_monday -= timedelta(days=7)
        return this_monday

    if name == "pledge":
        # 质押：季度披露，季末后约 1-2 月才有官方数据公开。
        # 用最近"已公开"的季度披露窗口：3/31→6/1, 6/30→9/1, 9/30→12/1, 12/31→3/1（次年）
        # 简化：取最近一次"季末 + 60 天"作为锚点
        # 即在 3/1, 6/1, 9/1, 12/1 之后能拿到上一季度的数据
        windows = []
        for m in (3, 6, 9, 12):
            for delta_y in (0, -1):
                d = datetime(now.year + delta_y, m, 1)
                if d <= now:
                    windows.append(d)
        return max(windows) if windows else now - timedelta(days=90)

    # 默认：24 小时倒计时（兜底）
    return now - timedelta(hours=24)


def _load_from_disk(name: str) -> Optional[dict]:
    """
    读盘 + 新鲜度判断。
    新鲜度规则：文件 mtime >= "最近一次该缓存应该更新的时刻"。
    例如龙虎榜：如果今天 18:00 已过且缓存是今早写的（晚于昨晚 17:30 但早于今天 17:30），
    那它已经错过了今天的更新窗口，必须重拉。
    """
    path = _disk_path(name)
    if not path.exists():
        return None
    mtime_ts = path.stat().st_mtime
    mtime = datetime.fromtimestamp(mtime_ts)
    anchor = _last_refresh_anchor(name)
    if mtime < anchor:
        gap_h = (anchor - mtime).total_seconds() / 3600
        logger.info("%s 磁盘缓存已过期：写入于 %s，最近更新锚点 %s（差 %.1fh），重拉",
                    name, mtime.strftime("%Y-%m-%d %H:%M"),
                    anchor.strftime("%Y-%m-%d %H:%M"), gap_h)
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        logger.info("%s 磁盘缓存命中：%d 条（写入于 %s，下次锚点过后才重拉）",
                    name, len(data), mtime.strftime("%Y-%m-%d %H:%M"))
        return data
    except Exception as e:
        logger.warning("%s 磁盘缓存读取失败: %s", name, str(e)[:80])
        return None


def _save_to_disk(name: str, data: dict) -> None:
    """把内存缓存写回磁盘。失败不影响内存使用，仅丢提示。"""
    path = _disk_path(name)
    try:
        # 先写临时文件再 rename，避免半路崩溃留下不完整 json
        tmp = path.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
        tmp.replace(path)
        logger.info("%s 磁盘缓存已写入：%d 条 → %s", name, len(data), path.name)
    except Exception as e:
        logger.warning("%s 磁盘缓存保存失败: %s", name, str(e)[:80])


# ─────────────────────────────────────────────
# 名称缓存：沪+深 全 A 股
# ─────────────────────────────────────────────
def _load_names() -> None:
    """加载沪深两市全 A 股名称映射。优先磁盘命中，过期/缺失才走网络。"""
    # 1) 磁盘命中：秒级返回
    disk = _load_from_disk("names")
    if disk:
        _NAME_CACHE.update(disk)
        _CACHE_LOADED["names"] = True
        return

    # 2) 网络拉取
    import akshare as ak
    count_before = len(_NAME_CACHE)

    # 上海主板
    try:
        df = ak.stock_info_sh_name_code(symbol="主板A股")
        if df is not None and "证券代码" in df.columns and "证券简称" in df.columns:
            for _, row in df.iterrows():
                code = str(row["证券代码"]).zfill(6)
                _NAME_CACHE[code] = str(row["证券简称"]).strip()
    except Exception as e:
        logger.warning("上海主板名称加载失败: %s", str(e)[:80])

    # 上海科创板
    try:
        df = ak.stock_info_sh_name_code(symbol="科创板")
        if df is not None and "证券代码" in df.columns and "证券简称" in df.columns:
            for _, row in df.iterrows():
                code = str(row["证券代码"]).zfill(6)
                _NAME_CACHE[code] = str(row["证券简称"]).strip()
    except Exception as e:
        logger.warning("科创板名称加载失败: %s", str(e)[:80])

    # 深圳 A 股
    try:
        df = ak.stock_info_sz_name_code(symbol="A股列表")
        if df is not None and "A股代码" in df.columns and "A股简称" in df.columns:
            for _, row in df.iterrows():
                code = str(row["A股代码"]).zfill(6)
                _NAME_CACHE[code] = str(row["A股简称"]).strip().replace(" ", "")
    except Exception as e:
        logger.warning("深圳A股名称加载失败: %s", str(e)[:80])

    _CACHE_LOADED["names"] = True
    logger.info("名称缓存网络加载完成：新增 %d 条，共 %d 条",
                len(_NAME_CACHE) - count_before, len(_NAME_CACHE))
    # 3) 持久化：达到一定规模才写盘，避免只拉到几百条的残缺数据污染磁盘
    if len(_NAME_CACHE) >= 3000:
        _save_to_disk("names", _NAME_CACHE)
    else:
        logger.info("名称仅 %d 条，未达到 3000 条门槛，跳过磁盘写入", len(_NAME_CACHE))


# ─────────────────────────────────────────────
# 质押缓存：最近 4 个季度，逐个尝试
# ─────────────────────────────────────────────
def _latest_quarter_ends(n: int = 4) -> list:
    """返回最近 n 个季末日期字符串（YYYYMMDD），从最新往前。"""
    today = datetime.now()
    ends = []
    # 当前季度的上一个季末
    year, month = today.year, today.month
    quarter_month = (month - 1) // 3 * 3   # 0, 3, 6, 9
    if quarter_month == 0:
        year -= 1
        quarter_month = 12
    for _ in range(n):
        last_day_map = {3: 31, 6: 30, 9: 30, 12: 31}
        d = datetime(year, quarter_month, last_day_map[quarter_month])
        ends.append(d.strftime("%Y%m%d"))
        if quarter_month == 3:
            year -= 1; quarter_month = 12
        else:
            quarter_month -= 3
    return ends


def _load_pledge() -> None:
    # 1) 磁盘命中
    disk = _load_from_disk("pledge")
    if disk:
        for k, v in disk.items():
            try:
                _PLEDGE_CACHE[k] = float(v)
            except (TypeError, ValueError):
                continue
        _CACHE_LOADED["pledge"] = True
        return

    # 2) 网络拉取
    import akshare as ak
    for date in _latest_quarter_ends(4):
        try:
            df = ak.stock_gpzy_pledge_ratio_em(date=date)
            if df is None or df.empty:
                continue
            code_col = next((c for c in df.columns if "股票代码" in c or c == "代码"), None)
            ratio_col = next((c for c in df.columns if "质押比例" in c), None)
            if not code_col or not ratio_col:
                continue
            for _, row in df.iterrows():
                code = str(row[code_col]).zfill(6)
                try:
                    v = float(row[ratio_col])
                    _PLEDGE_CACHE[code] = v / 100 if v > 1 else v
                except (TypeError, ValueError):
                    continue
            _CACHE_LOADED["pledge"] = True
            logger.info("质押缓存网络加载完成 (date=%s)：共 %d 条", date, len(_PLEDGE_CACHE))
            # 3) 落盘
            if len(_PLEDGE_CACHE) >= 1000:
                _save_to_disk("pledge", _PLEDGE_CACHE)
            return
        except Exception as e:
            logger.debug("质押 %s 跳过: %s", date, str(e)[:60])
    logger.warning("所有季度的质押数据加载均失败")


# ─────────────────────────────────────────────
# 龙虎榜近3月统计缓存
# ─────────────────────────────────────────────
def _load_lhb() -> None:
    # 1) 磁盘命中
    disk = _load_from_disk("lhb")
    if disk:
        _LHB_CACHE.update(disk)
        _CACHE_LOADED["lhb"] = True
        return

    # 2) 网络拉取
    import akshare as ak
    try:
        df = ak.stock_lhb_stock_statistic_em(symbol="近三月")
        if df is None or df.empty:
            return
        code_col = next((c for c in df.columns if c == "代码" or "股票代码" in c), None)
        date_col = next((c for c in df.columns if "最近上榜日" in c or "上榜日" in c), None)
        cnt_col  = next((c for c in df.columns if "上榜次数" in c), None)
        if not code_col:
            return
        for _, row in df.iterrows():
            code = str(row[code_col]).zfill(6)
            _LHB_CACHE[code] = {
                "on_lhb": True,
                "last_date": str(row[date_col]) if date_col else None,
                "count": int(row[cnt_col]) if cnt_col else None,
            }
        _CACHE_LOADED["lhb"] = True
        logger.info("龙虎榜近3月缓存网络加载完成：共 %d 条", len(_LHB_CACHE))
        # 3) 落盘
        if len(_LHB_CACHE) >= 500:
            _save_to_disk("lhb", _LHB_CACHE)
    except Exception as e:
        logger.warning("龙虎榜缓存加载失败: %s", str(e)[:80])


# ─────────────────────────────────────────────
# 对外查询接口
# ─────────────────────────────────────────────
def get_name(code: str) -> Optional[str]:
    """优先查启动缓存；未命中时单股兜底（stock_individual_info_em），结果回填缓存。"""
    code = code.zfill(6)
    cached = _NAME_CACHE.get(code)
    if cached:
        return cached
    # 兜底：单股查询（深市缓存加载失败时这里救场）
    try:
        import akshare as ak
        df = ak.stock_individual_info_em(symbol=code)
        if df is not None and not df.empty:
            row = df[df["item"].astype(str).str.contains("简称", na=False)]
            if not row.empty:
                name = str(row.iloc[0]["value"]).strip()
                if name and name != "nan":
                    _NAME_CACHE[code] = name
                    return name
    except Exception as e:
        logger.debug("单股名称兜底失败 %s: %s", code, str(e)[:80])
    return None


def get_pledge_ratio(code: str) -> Optional[float]:
    """返回质押比例 (0~1)，未命中返回 None。"""
    return _PLEDGE_CACHE.get(code.zfill(6))


def pledge_loaded() -> bool:
    return _CACHE_LOADED["pledge"]


def get_lhb_info(code: str) -> dict:
    """返回 {on_lhb, last_date, count}；未上榜返回 {on_lhb: False}。"""
    info = _LHB_CACHE.get(code.zfill(6))
    if info:
        return info
    return {"on_lhb": False, "last_date": None, "count": 0}


def lhb_loaded() -> bool:
    return _CACHE_LOADED["lhb"]


# ─────────────────────────────────────────────
# 启动入口
# ─────────────────────────────────────────────
def preload_all_blocking() -> None:
    """在后台线程中执行，耗时约 15-30 秒。完成后所有诊断变快。"""
    with _CACHE_LOCK:
        if any(_CACHE_LOADED.values()):
            return   # 已加载
    try:
        _load_names()
    except Exception as e:
        logger.exception("名称缓存异常: %s", e)
    try:
        _load_pledge()
    except Exception as e:
        logger.exception("质押缓存异常: %s", e)
    try:
        _load_lhb()
    except Exception as e:
        logger.exception("龙虎榜缓存异常: %s", e)


def preload_async() -> None:
    """fire-and-forget，启动时调用，不阻塞服务。"""
    t = threading.Thread(target=preload_all_blocking, name="cache-preloader", daemon=True)
    t.start()
