"""
API 路由。

诊股 / 导出：
  POST /api/diagnose                  — 主诊断接口（支持多股 + 仓位）
  POST /api/commentary                — 异步 AI 点评（portfolio 或 deep 模式）
  GET  /api/diag/kline                — 诊股结果页 OHLCV
  GET  /api/export/{html,excel,pdf}   — 报告导出

我的（持仓 / 自选）：
  GET    /api/my/list                 — 列表（type=watchlist|portfolio）
  POST   /api/my/add                  — 新增
  PATCH  /api/my/{id}                 — 修改
  DELETE /api/my/{id}                 — 删除
  GET    /api/my/spot                 — 现价批量拉取
  POST   /api/my/trade                — 买卖（自动更新成本 + 写流水）
  POST   /api/my/enrich_industries    — 后台补板块
  GET    /api/my/risks                — 五类暴雷前兆扫描

交易流水：
  GET    /api/my/transactions         — 列表
  POST   /api/my/transactions         — 新增
  DELETE /api/my/transactions/{tx_id} — 删除
  POST   /api/my/transactions/recalc  — 从流水重算 holdings

复盘：
  GET    /api/dashboard               — 当日复盘 payload
  GET    /api/dashboard/dates         — 历史快照日期列表
  POST   /api/dashboard/{date}/ai     — AI 一句话总结

筛选 / 分享：
  GET    /api/screener/strategies     — 8 套策略元数据
  POST   /api/screener/apply          — 应用策略
  POST   /api/share                   — 生成分享 token
"""
import asyncio
import time
import logging
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, Any, Tuple, Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, HTMLResponse

from api.schemas import DiagnoseRequest, DiagnoseResponse, HoldingAdd, HoldingUpdate, TradeRequest, TransactionAdd
from engine import data_fetcher as df
from engine import diagnostics as diag
from engine import holdings
from engine import transactions as txns
from engine.allocation import calc_weights, SCHEME_META, stock_signal_multiplier
from engine.market_signal import get_market_signal
from engine.cost_calc import build_buy_list
from engine.commentary import batch_commentary, DISCLAIMER
from config import WEIGHT_FUNDAMENTAL, WEIGHT_CAPITAL_FLOW, WEIGHT_TECHNICAL, WEIGHT_RISK, WEIGHT_LIQUIDITY

logger = logging.getLogger(__name__)

router = APIRouter()

# 模块级缓存，存储最近一次诊断结果（单用户本地工具）
_last_result: Dict[str, Any] = {}
_executor = ThreadPoolExecutor(max_workers=64)   # 单股 8 并发，避免多股排队超时

# ─────────────────────────────────────────────
# 字段级缓存：(code, field_name) → (timestamp, result_dict)
#   · 每个 fetcher 成功后会写入；后续若该 fetcher 失败/超时，回退到缓存
#   · 这样多次诊断会累积补全数据，单次抖动不再导致字段时有时无
# ─────────────────────────────────────────────
_FIELD_CACHE: Dict[Tuple[str, str], Tuple[float, Any]] = {}
_CACHE_TTL = 30 * 60   # 30 分钟


def _has_useful_data(result: Any) -> bool:
    """判断一个 fetcher 的返回是否有可用数据（区分'获取失败'和'真的没数据'）。"""
    if result is None:
        return False
    if not isinstance(result, dict):
        return True
    # 字典：至少有一个非 error 字段值非空
    for k, v in result.items():
        if k == "error":
            continue
        if v not in (None, "", [], {}, False):
            return True
    # 无 error 也算成功（例如龙虎榜"未上榜"返回空但有效）
    return result.get("error") in (None, "")


async def _run(fn, *args, timeout: float = 10.0, **kwargs):
    """执行同步函数，超过 timeout 秒则返回 None。"""
    loop = asyncio.get_event_loop()
    try:
        return await asyncio.wait_for(
            loop.run_in_executor(_executor, lambda: fn(*args, **kwargs)),
            timeout=timeout,
        )
    except asyncio.TimeoutError:
        # 降级为 INFO：超时通常会被字段级缓存或上层多源 fallback 接住
        # 真正失败由 _run_with_retry_cache 在所有重试都失败后才 WARN
        logger.info("调用超时: %s", fn.__name__)
        return None
    except Exception as e:
        logger.info("调用异常 %s: %s", fn.__name__, str(e)[:80])
        return None


# ─────────────────────────────────────────────
# 按接口限流：同一个 field 同一时刻最多 1 个并发请求，且相邻请求间至少 250ms
#   避免 3+ 只股票同时打同一个东方财富接口被识别为爬虫而断连
# ─────────────────────────────────────────────
_FIELD_SEMAPHORES: Dict[str, asyncio.Semaphore] = {}
_FIELD_LAST_CALL: Dict[str, float] = {}
# 同一接口相邻调用最小间隔（秒）。fund_flow / hist 接口需要 1s+ 间隔避免被断连。
_MIN_INTERVAL_PER_FIELD = {
    "fund_flow":  1.2,   # 东方财富资金流
    "hist":       0.6,   # EM 历史日线
    "roe":        0.4,
    "pe_pb":      0.4,
    "margin":     0.4,
    "northbound": 0.4,
}
_DEFAULT_INTERVAL = 0.3


def _get_field_sem(field: str) -> asyncio.Semaphore:
    sem = _FIELD_SEMAPHORES.get(field)
    if sem is None:
        sem = asyncio.Semaphore(1)
        _FIELD_SEMAPHORES[field] = sem
    return sem


async def _throttled_run(field: str, fn, *args, timeout: float):
    """对同一 field 串行 + 节流后再调用 _run。"""
    async with _get_field_sem(field):
        last = _FIELD_LAST_CALL.get(field, 0.0)
        elapsed = time.time() - last
        min_gap = _MIN_INTERVAL_PER_FIELD.get(field, _DEFAULT_INTERVAL)
        if 0 < elapsed < min_gap:
            await asyncio.sleep(min_gap - elapsed)
        _FIELD_LAST_CALL[field] = time.time()
        return await _run(fn, *args, timeout=timeout)


async def _run_with_retry_cache(code: str, field: str, fn, *args,
                                  timeout: float = 10.0, retries: int = 2):
    """
    带重试 + 字段级缓存兜底的调用。
    1. 先调一次接口
    2. 如果返回 None 或没有有用数据，最多再重试 `retries` 次（短退避）
    3. 都失败时，若 30 分钟内有缓存值，使用缓存
    成功时把结果写入缓存，下次失败可以回退。
    """
    key = (code, field)

    result = await _throttled_run(field, fn, *args, timeout=timeout)
    if _has_useful_data(result):
        _FIELD_CACHE[key] = (time.time(), result)
        return result

    # 重试（最多 retries 次，退避 0.6s / 1.2s / 1.8s... — 节流后断连更少，但失败时也给对方喘息）
    for attempt in range(retries):
        await asyncio.sleep(0.6 * (attempt + 1))
        logger.info("[%s/%s] 第 %d 次重试", code, field, attempt + 1)
        result_retry = await _throttled_run(field, fn, *args, timeout=timeout)
        if _has_useful_data(result_retry):
            _FIELD_CACHE[key] = (time.time(), result_retry)
            return result_retry
        result = result_retry or result   # 保留最新失败结果

    # 重试都失败 → 查缓存
    cached = _FIELD_CACHE.get(key)
    if cached:
        ts, val = cached
        if time.time() - ts < _CACHE_TTL:
            logger.info("[%s/%s] %d 次重试均失败，使用 %.0f 秒前的缓存",
                        code, field, retries, time.time() - ts)
            return val

    # 全军覆没（重试 + 缓存都没救活）→ 这才是真正值得 WARNING 的失败
    logger.warning("[%s/%s] 数据彻底失败：%d 次重试均失败，无可用缓存",
                   code, field, retries)
    return result


async def _diagnose_one(code: str, spot_info: dict) -> dict:
    """并发获取单只股票所有维度数据并评分。"""
    from engine import cache

    info = spot_info.get(code, {})
    price    = info.get("price")
    circ_cap = info.get("circ_cap")
    # 名称优先级：spot_info > 启动缓存 > 单股兜底 > 代码
    # cache.get_name 在未命中缓存时会做单股网络兜底（同步），用 to_thread 防止阻塞事件循环
    name = info.get("name") if (info.get("name") and info.get("name") != code) else None
    if not name:
        name = (await asyncio.to_thread(cache.get_name, code)) or code
    spot_ok = bool(price)

    # 并发获取所有数据（每项 2 次重试 + 字段级缓存兜底）。
    # roe / north / hist 等接口偶尔 > 15s，故 timeout 给得宽松。
    hist, pe_pb, roe_data, fund_flow, lhb_data, pledge_data, north_data, margin_data, catalysts, rating, industry, goodwill = await asyncio.gather(
        _run_with_retry_cache(code, "hist",       df.hist_daily,     code, timeout=18.0),
        _run_with_retry_cache(code, "pe_pb",      df.get_pe_pb,      code, timeout=14.0),
        _run_with_retry_cache(code, "roe",        df.get_roe_growth, code, timeout=22.0),
        _run_with_retry_cache(code, "fund_flow",  df.get_fund_flow,  code, timeout=15.0),
        _run_with_retry_cache(code, "lhb",        df.get_lhb,        code, timeout=6.0),
        _run_with_retry_cache(code, "pledge",     df.get_pledge,     code, timeout=6.0),
        # 北向：切到 detail 接口，单股首次 ~6s，命中 24h 缓存后 ~10ms；重试 1 次足够
        _run_with_retry_cache(code, "northbound", df.get_northbound, code, timeout=15.0, retries=1),
        _run_with_retry_cache(code, "margin",     df.get_margin,     code, timeout=12.0),
        # 催化剂事件（Serenity 方法论的时间维度）— 两种模式都拉，~600ms/股，便宜
        _run_with_retry_cache(code, "catalysts",  df.get_catalysts,  code, timeout=8.0, retries=1),
        # 机构评级（含一致目标价）— 两种模式都拉，做研报覆盖度指标
        _run_with_retry_cache(code, "rating",     df.get_institute_rating, code, timeout=10.0, retries=1),
        # 行业归属 + 产业链位置（EM emweb 接口能用，含 7 天缓存）
        _run_with_retry_cache(code, "industry",   df.get_industry_info,    code, timeout=8.0, retries=1),
        # 商誉 / 净资产占比（EM emweb F10 资产负债表，7 天缓存）
        _run_with_retry_cache(code, "goodwill",   df.get_goodwill_ratio,   code, timeout=10.0, retries=1),
        return_exceptions=False,
    )

    if pe_pb    is None: pe_pb    = {"error": "请求超时"}
    if roe_data is None: roe_data = {"error": "请求超时"}
    if fund_flow   is None: fund_flow   = {"error": "请求超时"}
    if lhb_data    is None: lhb_data    = {"error": "请求超时"}
    if pledge_data is None: pledge_data = {"error": "请求超时"}
    if north_data  is None: north_data  = {"error": "请求超时"}
    if margin_data is None: margin_data = {"error": "请求超时"}
    if catalysts   is None: catalysts   = {"items": [], "counts": {}, "error": "请求超时"}
    if rating      is None: rating      = {"items": [], "consensus": None, "target_avg": None, "error": "请求超时"}
    if industry    is None: industry    = {"industry": None, "chain_position": "unknown", "chain_label": "未分类", "error": "请求超时"}
    if goodwill    is None: goodwill    = {"goodwill": None, "parent_equity": None, "ratio": None, "error": "请求超时"}

    # 价格兜底：bid_ask → stock_value_em 当日收盘
    if not price and pe_pb.get("close"):
        price = pe_pb["close"]

    # 流通市值：stock_value_em 直接给出（要先于 calc_technicals 拿到，用于换手率计算）
    if not circ_cap and pe_pb.get("circ_cap"):
        circ_cap = pe_pb["circ_cap"]

    # 计算技术指标（传入 circ_cap，腾讯源没 turnover 时可自算）
    tech_data = df.calc_technicals(hist, circ_cap=circ_cap) if hist is not None else {}

    # 行业 PE 对比（基于已拿到的 pe_pb.pe + industry.industry）
    industry_pe = await asyncio.to_thread(
        df.get_industry_pe_compare,
        code, pe_pb.get("pe"), industry.get("industry"),
    )

    # 价格兜底续：hist_daily 最后收盘
    if not price and tech_data.get("price"):
        price = tech_data["price"]

    dims = {
        "fundamental":  diag.score_fundamental(pe_pb, roe_data, industry_pe=industry_pe),
        "capital_flow": diag.score_capital_flow(fund_flow, lhb_data, north_data, margin_data),
        "technical":    diag.score_technical(tech_data),
        "risk":         diag.score_risk(name, pledge_data,
                                          goodwill_ratio=goodwill.get("ratio"),
                                          goodwill_date=goodwill.get("date")),
        "liquidity":    diag.score_liquidity(tech_data, circ_cap),
    }

    comp = diag.composite(dims)

    return {
        "code": code,
        "name": name,
        "price": price,
        "price_date": info.get("date") or pe_pb.get("date"),
        "circ_cap": circ_cap,
        "std60": tech_data.get("std60"),
        "dimensions": dims,
        "composite_score": comp["score"],
        "composite_stars": comp["stars"],
        "vetoed": comp["vetoed"],
        "veto_reason": comp["veto_reason"],
        "low_score_warning": comp["low_score_warning"],
        "catalysts": catalysts,    # 两种模式都返回（资产配置 + 诊股都能看）
        "rating": rating,          # 同上：含一致目标价、机构覆盖度
        "industry": industry,      # 行业归属 + 产业链位置（上/中/下游）
        "commentary": None,
        "commentary_error": None,
        "fetch_error": info.get("error") if not spot_ok else None,
    }



@router.get("/api/diag/kline")
async def get_diag_kline(code: str, days: int = 120):
    """诊股结果页的完整日 K：返回 OHLCV + 前端算 MA。"""
    code = (code or "").strip()
    if not code:
        raise HTTPException(status_code=400, detail="缺少 code")
    loop = asyncio.get_event_loop()
    kdf = await loop.run_in_executor(_executor, lambda: df.hist_daily(code, days=days))
    if kdf is None or kdf.empty:
        return {"code": code, "items": [], "error": "K 线数据不可用"}

    items = []
    for _, row in kdf.iterrows():
        d = row["date"]
        date_str = d.strftime("%Y-%m-%d") if hasattr(d, "strftime") else str(d)[:10]
        try:
            items.append({
                "time":   date_str,
                "open":   float(row["open"])   if row.get("open")   is not None else None,
                "high":   float(row["high"])   if row.get("high")   is not None else None,
                "low":    float(row["low"])    if row.get("low")    is not None else None,
                "close":  float(row["close"])  if row.get("close")  is not None else None,
                "volume": float(row["volume"]) if row.get("volume") is not None else 0.0,
            })
        except (TypeError, ValueError):
            continue
    return {"code": code, "items": items}


@router.post("/api/diagnose", response_model=DiagnoseResponse)
async def diagnose(req: DiagnoseRequest):
    codes = req.stock_codes
    total_capital = req.total_capital

    # batch_spot 并发调用 bid_ask，每股约 4-6 秒，20 秒足够
    spot_info = await _run(df.batch_spot, codes, timeout=20.0)
    if spot_info is None:
        spot_info = {}

    # 并发诊断所有股票
    raw_stocks = await asyncio.gather(*[_diagnose_one(c, spot_info) for c in codes])
    raw_stocks = list(raw_stocks)

    # 仓位分配（仅当用户传入 total_capital 时才计算）
    # 三层信号叠加：
    #   ① 大盘宏观信号 → market_coef 缩放总仓位
    #   ② 个股微观信号 → stock_signal_multiplier 调整每股权重
    #   ③ 用户研究深度 → 单股 cap 上限（三档：浅/中/深）
    allocation = None
    market = None
    if total_capital and total_capital > 0:
        # 大盘信号（落盘缓存，~10ms）
        market = await asyncio.to_thread(get_market_signal)
        market_coef = market.get("coef") or 0.55

        codes_all = [s["code"] for s in raw_stocks]
        # 三档并行：每档独立加 cap，但都注入相同的大盘系数 + 个股微观乘子
        weights_by_depth = {
            depth: calc_weights(
                raw_stocks,
                research_depths={c: depth for c in codes_all},
                market_coef=market_coef,
                apply_stock_signals=True,
            )
            for depth in ("shallow", "medium", "deep")
        }
        weights_config = {
            "fundamental": WEIGHT_FUNDAMENTAL,
            "capital_flow": WEIGHT_CAPITAL_FLOW,
            "technical": WEIGHT_TECHNICAL,
            "risk": WEIGHT_RISK,
            "liquidity": WEIGHT_LIQUIDITY,
        }
        schemes = {}
        for key in SCHEME_META:
            by_depth = {}
            for depth in ("shallow", "medium", "deep"):
                buy = build_buy_list(raw_stocks, weights_by_depth[depth][key], total_capital)
                by_depth[depth] = {
                    "buy_list": buy["rows"],
                    "summary": {
                        "total_invested": buy["total_invested"],
                        "total_fees": buy["total_fees"],
                        "remaining_cash": buy["remaining_cash"],
                    },
                }
            # 默认 buy_list/summary 用「中」档（兼容现有字段）
            schemes[key] = {
                "scheme_key": key,
                "name": SCHEME_META[key]["name"],
                "description": SCHEME_META[key]["description"],
                "applicable": SCHEME_META[key]["applicable"],
                "buy_list": by_depth["medium"]["buy_list"],
                "summary":  by_depth["medium"]["summary"],
                "by_depth": by_depth,
            }
        allocation = {
            "weights_used": weights_config,
            "schemes": schemes,
            "market": market,   # 大盘信号（PE 分位 / RSI / 系数 / 一句话判断）
        }

    # 给每只股的诊断结果挂上微观信号说明（前端可显示加成原因）
    for s in raw_stocks:
        sig = stock_signal_multiplier(s)
        s["signal"] = sig   # {multiplier, reasons[]}

    now = datetime.now()
    data_date = max(
        (s.get("price_date") or "" for s in raw_stocks),
        default=now.strftime("%Y-%m-%d")
    )

    response = {
        "generated_at": now.strftime("%Y-%m-%d %H:%M:%S"),
        "data_date": data_date,
        "total_capital": total_capital,
        "stock_count": len(codes),
        "passed_count": sum(1 for s in raw_stocks if not s.get("vetoed")),
        "vetoed_count": sum(1 for s in raw_stocks if s.get("vetoed")),
        "stocks": raw_stocks,
        "allocation": allocation,
    }

    global _last_result
    _last_result = response
    return response


# ─────────────────────────────────────────────
# 导出路由
# ─────────────────────────────────────────────
@router.get("/api/export/html")
async def export_html():
    if not _last_result:
        raise HTTPException(status_code=404, detail="请先执行诊断")
    from export.html_export import render_html
    html = render_html(_last_result)
    fname = _export_filename("html")
    # HTTP header 不支持非 ASCII，用 RFC 5987 utf-8 编码
    from urllib.parse import quote
    return HTMLResponse(content=html, headers={
        "Content-Disposition": f"attachment; filename=report.html; filename*=UTF-8''{quote(fname)}"
    })


@router.get("/api/export/excel")
async def export_excel():
    if not _last_result:
        raise HTTPException(status_code=404, detail="请先执行诊断")
    from export.excel_export import render_excel
    from urllib.parse import quote
    from fastapi.responses import Response
    path = render_excel(_last_result)
    fname = _export_filename("xlsx")
    with open(path, "rb") as f:
        content = f.read()
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f"attachment; filename=report.xlsx; filename*=UTF-8''{quote(fname)}"
        },
    )


def _export_filename(ext: str) -> str:
    """根据 _last_result 类型生成文件名：配置/单股诊断/通用"""
    has_alloc = bool(_last_result.get("allocation"))
    stocks = _last_result.get("stocks") or []
    ts = datetime.now().strftime("%Y-%m-%d_%H-%M")
    if has_alloc:
        return f"资产配置报告_{ts}.{ext}"
    if len(stocks) == 1:
        s = stocks[0]
        name_clean = (s.get("name") or s.get("code", "")).replace("/", "_").replace(" ", "")
        return f"单股诊断_{name_clean}_{s.get('code', '')}_{ts}.{ext}"
    return f"诊断报告_{ts}.{ext}"


@router.post("/api/commentary")
async def get_commentary(payload: dict):
    """
    为单只股票生成 AI 点评。
    payload = {"stock": {...诊断结果...}, "mode": "portfolio" | "deep"}
    mode="deep" 时并发拉取近期新闻 + 财报趋势 + 机构评级作为上下文。
    """
    from engine.commentary import generate_for_stock

    # 兼容旧调用方式：直接传整个 stock 对象
    if "code" in payload and "stock" not in payload:
        stock = payload
        mode = "portfolio"
    else:
        stock = payload.get("stock") or {}
        mode = (payload.get("mode") or "portfolio").lower()

    code = stock.get("code")
    context = None

    if mode == "deep" and code:
        # 并发拉两块上下文：新闻 + 财报趋势（带重试 + 缓存）
        # 催化剂、机构评级已在主诊断流程拉过（stock.catalysts / stock.rating），无需重复
        news, trend = await asyncio.gather(
            _run_with_retry_cache(code, "news",     df.get_news,           code, timeout=10.0),
            _run_with_retry_cache(code, "earnings", df.get_earnings_trend, code, timeout=15.0),
            return_exceptions=False,
        )
        # 催化剂、评级直接从 stock 顶层透传（供 LLM prompt + 前端 deep-context 渲染）
        context = {"news": news, "earnings_trend": trend,
                   "rating": stock.get("rating"),
                   "catalysts": stock.get("catalysts")}

    result = await generate_for_stock(stock, mode=mode, context=context)

    # 写回 _last_result + 把上下文也存进去，下次导出时可呈现
    global _last_result
    if _last_result and "stocks" in _last_result:
        matched = False
        for s in _last_result["stocks"]:
            if s.get("code") == result["code"]:
                s["commentary"] = result["commentary"]
                s["commentary_error"] = result.get("error")
                if context:
                    s["_deep_context"] = context
                matched = True
                logger.info("[%s] commentary 已回写 _last_result (mode=%s, len=%d)",
                            code, mode, len(result.get("commentary") or ""))
                break
        if not matched:
            logger.warning("[%s] commentary 回写失败：_last_result.stocks 中无该 code（当前 codes=%s）",
                           code, [s.get("code") for s in _last_result["stocks"]])
    else:
        logger.warning("[%s] commentary 回写失败：_last_result 为空或无 stocks", code)

    return {
        "code": result["code"],
        "commentary": result["commentary"],
        "error": result["error"],
        "context": context if mode == "deep" else None,
    }


@router.get("/api/debug/last")
async def debug_last():
    """临时调试接口：查 _last_result 里 stocks 的 commentary 是否还在"""
    if not _last_result:
        return {"empty": True}
    return {
        "stock_count": len(_last_result.get("stocks", [])),
        "stocks": [
            {
                "code": s.get("code"),
                "commentary_len": len(s.get("commentary") or ""),
                "has_deep_ctx": bool(s.get("_deep_context")),
            }
            for s in _last_result.get("stocks", [])
        ],
    }


@router.get("/api/export/pdf")
async def export_pdf():
    """
    导出 PDF。如果有股票还没生成 AI 点评（用户没等 commentary 加载完就点导出），
    主动同步补齐——保证 PDF 内容完整。
    深度模式 commentary 每只股 ~15-30s；多股时合理并发。
    """
    if not _last_result:
        raise HTTPException(status_code=404, detail="请先执行诊断")

    # 1) 查哪些股缺 commentary，补齐
    missing = [
        s for s in _last_result.get("stocks", [])
        if not s.get("commentary") and not s.get("commentary_error")
    ]
    if missing:
        from engine.commentary import generate_for_stock
        # 单股诊断（无 allocation）→ deep 模式；否则 portfolio
        mode = "deep" if not _last_result.get("allocation") else "portfolio"
        logger.info("PDF 导出：%d 只股缺 commentary，正在补齐（mode=%s）",
                    len(missing), mode)

        async def _fill(stock):
            code = stock.get("code")
            context = None
            if mode == "deep" and code:
                news, trend = await asyncio.gather(
                    _run_with_retry_cache(code, "news",     df.get_news,           code, timeout=10.0),
                    _run_with_retry_cache(code, "earnings", df.get_earnings_trend, code, timeout=15.0),
                    return_exceptions=False,
                )
                context = {"news": news, "earnings_trend": trend,
                           "rating": stock.get("rating"),
                           "catalysts": stock.get("catalysts")}
            result = await generate_for_stock(stock, mode=mode, context=context)
            stock["commentary"] = result["commentary"]
            stock["commentary_error"] = result.get("error")
            if context:
                stock["_deep_context"] = context

        await asyncio.gather(*[_fill(s) for s in missing])

    from export.pdf_export import render_pdf
    path = render_pdf(_last_result)
    return FileResponse(path, media_type="application/pdf", filename=_export_filename("pdf"))


# ─────────────────────────────────────────────
# 持仓 / 自选股 API
# ─────────────────────────────────────────────
@router.get("/api/my/list")
async def my_list(type: Optional[str] = None):
    """列出所有持仓/自选；type 留空返回全部。"""
    try:
        items = holdings.list_all(type)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"items": items, "count": len(items)}


@router.post("/api/my/add")
async def my_add(payload: HoldingAdd):
    """添加或更新（同 code+type upsert）。"""
    try:
        item = holdings.add(
            code=payload.code,
            type_=payload.type,
            cost_price=payload.cost_price,
            shares=payload.shares,
            notes=payload.notes,
            sell_conditions=payload.sell_conditions,
            target_price=payload.target_price,
            target_pct=payload.target_pct,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"ok": True, "item": item}


@router.patch("/api/my/{item_id}")
async def my_update(item_id: int, payload: HoldingUpdate):
    """修改 notes / cost_price / shares 等字段。"""
    fields = {k: v for k, v in payload.model_dump().items() if v is not None}
    item = holdings.update(item_id, **fields)
    if not item:
        raise HTTPException(status_code=404, detail="未找到记录")
    return {"ok": True, "item": item}


@router.delete("/api/my/{item_id}")
async def my_remove(item_id: int):
    if not holdings.remove(item_id):
        raise HTTPException(status_code=404, detail="未找到记录")
    return {"ok": True}


@router.get("/api/my/spot")
async def my_spot(codes: str = ""):
    """
    批量取持仓/自选的现价 + 昨收 + 今日涨跌。
    入参 codes: 逗号分隔的 6 位代码，如 600519,000858
    顺手把 spot 里的 name 持久化到 holdings 表（名称周更不变，下次免拉）
    """
    codes_list = [c.strip() for c in codes.split(",") if c.strip()]
    if not codes_list:
        return {"items": {}}

    loop = asyncio.get_event_loop()
    spot = await loop.run_in_executor(_executor, lambda: df.batch_spot(codes_list))

    # 持久化名称（已有非空 name 的不覆盖）
    name_map = {code: (s.get("name") or "") for code, s in spot.items() if s.get("name")}
    if name_map:
        holdings.set_names_batch(name_map)

    out: Dict[str, Any] = {}
    for code in codes_list:
        s = spot.get(code) or {}
        price = s.get("price")
        prev  = s.get("prev_close")
        amount = s.get("amount")    # 当日成交额；0 = 没成交（停牌）
        is_halted = (
            (amount is not None and amount == 0) or
            (price is not None and price == 0)
        )
        if is_halted and prev:
            price = prev    # 停牌用昨收作为显示价
        change_pct = None
        change_abs = None
        if not is_halted and price is not None and prev:
            change_abs = price - prev
            change_pct = (change_abs / prev) * 100 if prev else None
        out[code] = {
            "name":       s.get("name"),
            "price":      price,
            "prev_close": prev,
            "change":     change_abs,
            "change_pct": change_pct,
            "amount":     amount,
            "date":       s.get("date"),
            "is_halted":  is_halted,
        }
    return {"items": out}


@router.post("/api/my/trade")
async def my_trade(payload: TradeRequest):
    """
    买入 / 卖出。
    买入：加权平均成本合并到 portfolio（无持仓则新建，可继承 watchlist 的 notes）
    卖出：从 portfolio 扣减；清仓则删除并返回 realized_pnl
    """
    try:
        if payload.action == "buy":
            item = holdings.buy(payload.code, payload.price, payload.shares)
            return {"ok": True, "action": "buy", "item": item}
        else:
            result = holdings.sell(payload.code, payload.price, payload.shares)
            return {
                "ok": True,
                "action": "sell",
                "closed": result["closed"],
                "realized_pnl": result["realized_pnl"],
                "item": result["item"],
            }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


# ─────────────────────────────────────────────
# 交易流水（事实层）
#   GET    /api/my/transactions?code=X   — 拉该 code 的全部流水（按 trade_date asc）
#   POST   /api/my/transactions          — 补录历史交易（只插流水，不动 holdings）
#   DELETE /api/my/transactions/{id}     — 删一笔流水（修正录错）
#   POST   /api/my/transactions/recalc?code=X — 重放流水覆盖 holdings 的成本/持股/已实现
# ─────────────────────────────────────────────
@router.get("/api/my/transactions")
async def my_tx_list(code: str = ""):
    items = txns.list_for(code)
    # 同步带个 replay 状态出来，便于前端预览"重算后会变成什么"
    state = txns.replay(code) if code else None
    return {"items": items, "count": len(items), "replay": state}


@router.post("/api/my/transactions")
async def my_tx_add(payload: TransactionAdd):
    try:
        item = txns.record(
            code=payload.code,
            action=payload.action,
            price=payload.price,
            shares=payload.shares,
            fee=payload.fee or 0.0,
            notes=payload.notes,
            trade_date=payload.trade_date,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"ok": True, "item": item}


@router.delete("/api/my/transactions/{tx_id}")
async def my_tx_remove(tx_id: int):
    if not txns.remove(tx_id):
        raise HTTPException(status_code=404, detail="未找到流水")
    return {"ok": True}


@router.post("/api/my/transactions/recalc")
async def my_tx_recalc(code: str = ""):
    code = (code or "").strip()
    if not code:
        raise HTTPException(status_code=400, detail="缺少 code")
    try:
        result = holdings.apply_replay(code)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"ok": True, **result}


@router.post("/api/my/enrich_industries")
async def my_enrich_industries():
    """
    给「我的」里 industry 还是 NULL 的代码批量补板块。
    每只票 ~500ms（EM emweb F10，7 天缓存），并发上限 5。
    返回：{updated: int, items: {code: industry}}
    """
    missing = holdings.codes_missing_industry()
    if not missing:
        return {"updated": 0, "items": {}}

    sem = asyncio.Semaphore(5)
    loop = asyncio.get_event_loop()

    async def fetch_one(code: str):
        async with sem:
            try:
                info = await loop.run_in_executor(
                    _executor, lambda: df.get_industry_info(code))
                industry = (info or {}).get("industry")
                if industry:
                    holdings.set_industry(code, industry)
                return code, industry
            except Exception as e:
                logger.info("enrich industry %s 失败: %s", code, str(e)[:80])
                return code, None

    results = await asyncio.gather(*[fetch_one(c) for c in missing])
    items = {c: ind for c, ind in results if ind}
    return {"updated": len(items), "items": items}


# ═══════════════════════════════════════════════════════════
# 复盘看板
# ═══════════════════════════════════════════════════════════
from engine import dashboard as dash
from engine import snapshots


def _build_my_movers() -> Dict[str, Any]:
    """
    我的自选/持仓今日异动：
    所有 watchlist + portfolio 的代码合并去重 → 拉现价 → 包成列表。
    """
    items = holdings.list_all()           # 全部
    # 过滤 ETF / LOF / 封基 — 它们是被动指数/篮子，没有"个股异动"语义
    items = [it for it in items if not df._detect_fund_type(it["code"])]
    codes = list(dict.fromkeys(it["code"] for it in items))    # 去重保序
    if not codes:
        return {"items": [], "as_of": dash.trading_date_for_anchor()}

    spot = df.batch_spot(codes)
    # 按 code 聚合 holdings 信息（同代码取 portfolio > watchlist）
    by_code: Dict[str, Dict[str, Any]] = {}
    for it in items:
        cur = by_code.get(it["code"])
        if cur is None:
            by_code[it["code"]] = it
        elif it["type"] == "portfolio":
            by_code[it["code"]] = it    # portfolio 覆盖 watchlist

    movers = []
    for code in codes:
        s = spot.get(code) or {}
        h = by_code[code]
        price = s.get("price")
        prev  = s.get("prev_close")
        chg_pct = None
        if price is not None and prev:
            chg_pct = (price - prev) / prev * 100
        movers.append({
            "code":       code,
            "name":       s.get("name") or "",
            "price":      price,
            "change_pct": chg_pct,
            "industry":   h.get("industry"),
            "is_held":    h["type"] == "portfolio",
            "cost_price": h.get("cost_price"),
            "shares":     h.get("shares"),
        })
    return {"items": movers, "as_of": dash.trading_date_for_anchor()}


@router.get("/api/dashboard")
async def get_dashboard(date: Optional[str] = None, force: bool = False):
    """
    取某日复盘。date 为 None → 取最近一个交易日。
    缓存策略：
      - 已有当日 snapshot 且 updated_at >= 锚点 → 直接返回（force=False 时）
      - 否则现拉 + 写入 + 返回
    """
    target_date = date or dash.trading_date_for_anchor()
    snap = snapshots.get(target_date)
    fresh_required = force or not snap or dash.should_refetch(snap["updated_at"])

    # 只有「最新交易日」才允许重拉；历史日期一律读缓存
    is_latest = (target_date == dash.trading_date_for_anchor())
    if not is_latest:
        if not snap:
            raise HTTPException(status_code=404, detail=f"未找到 {target_date} 的复盘历史")
        return _format_response(snap, fetched_now=False)

    if fresh_required:
        loop = asyncio.get_event_loop()
        payload = await loop.run_in_executor(_executor, lambda: dash.build_payload())
        # 加 我的异动
        movers = await loop.run_in_executor(_executor, _build_my_movers)
        payload["my_movers"] = movers
        # 落盘
        snapshots.upsert(target_date, payload)
        # 清理旧记录
        snapshots.cleanup_old(keep_days=30)
        snap = snapshots.get(target_date)
        return _format_response(snap, fetched_now=True)

    return _format_response(snap, fetched_now=False)


def _format_response(snap: Dict[str, Any], fetched_now: bool) -> Dict[str, Any]:
    return {
        "date":        snap["date"],
        "payload":     snap["payload"],
        "ai_summary":  snap["ai_summary"],
        "fetched_now": fetched_now,
        "created_at":  snap["created_at"],
        "updated_at":  snap["updated_at"],
    }


@router.get("/api/dashboard/dates")
async def list_dashboard_dates():
    """列出最近 30 天有快照的日期（包含当前未生成的最新交易日，前端可点击触发）。"""
    cached = snapshots.list_dates(limit=30)
    latest = dash.trading_date_for_anchor()
    # 把最新交易日插到最前（即使还没写盘也允许选）
    if latest not in cached:
        cached = [latest] + cached
    return {"dates": cached}


@router.post("/api/dashboard/{date}/ai")
async def generate_dashboard_ai(date: str, force: bool = False):
    """
    给某日复盘生成 AI 一句话总结（DeepSeek）。
    已生成且 force=False → 直接返回缓存
    否则调用 LLM + 写盘
    """
    snap = snapshots.get(date)
    if not snap:
        raise HTTPException(status_code=404, detail=f"未找到 {date} 复盘")

    if snap.get("ai_summary") and not force:
        return {"summary": snap["ai_summary"], "cached": True}

    from engine.commentary import generate_review_summary
    result = await generate_review_summary(snap["payload"])
    if result.get("summary"):
        snapshots.set_ai_summary(date, result["summary"])
    return {
        "summary": result.get("summary") or "",
        "error":   result.get("error"),
        "cached":  False,
    }


from engine import risk_inbox


@router.get("/api/my/risks")
async def get_my_risks(force: bool = False):
    """扫描自选/持仓股的近期暴雷前兆（解禁 / 业绩预告 / 大股东减持）"""
    codes = list({*holdings.codes_of("watchlist"), *holdings.codes_of("portfolio")})
    if not codes:
        return {
            "summary": {"total": 0, "by_kind": {"release": 0, "forecast": 0, "reduction": 0}},
            "items": [],
            "generated_at": datetime.now().strftime("%Y-%m-%d"),
        }
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(
        _executor, lambda: risk_inbox.scan_my_risks(codes, force=force)
    )


# ═══════════════════════════════════════════════════════════
# 价值观筛选器
# ═══════════════════════════════════════════════════════════
from engine import screener


@router.get("/api/screener/strategies")
async def list_screener_strategies():
    return {"strategies": screener.list_strategies()}


@router.post("/api/screener/apply")
async def apply_screener_strategy(payload: dict):
    sid = (payload or {}).get("strategy_id")
    if not sid:
        raise HTTPException(status_code=400, detail="缺少 strategy_id")
    loop = asyncio.get_event_loop()
    result = await loop.run_in_executor(_executor, lambda: screener.apply_strategy(sid))
    if "error" in result:
        raise HTTPException(status_code=404, detail=result["error"])
    return result


@router.get("/api/my/forecasts")
async def get_my_forecasts():
    """返回自选/持仓股的最新业绩预告（含正面和负面）"""
    codes = set([*holdings.codes_of("watchlist"), *holdings.codes_of("portfolio")])
    if not codes:
        return {"items": {}, "generated_at": datetime.now().strftime("%Y-%m-%d")}

    loop = asyncio.get_event_loop()
    all_forecasts = await loop.run_in_executor(
        _executor, lambda: risk_inbox.fetch_all_forecasts()
    )
    by_code = {f["code"]: f for f in all_forecasts}
    items = {code: by_code[code] for code in codes if code in by_code}
    return {
        "items":        items,
        "generated_at": datetime.now().strftime("%Y-%m-%d"),
    }


@router.get("/api/my/holders")
async def get_my_holders():
    """返回自选/持仓股的最新股东户数变化。并发上限 5，当日缓存"""
    codes = list({*holdings.codes_of("watchlist"), *holdings.codes_of("portfolio")})
    if not codes:
        return {"items": {}}

    sem = asyncio.Semaphore(5)
    loop = asyncio.get_event_loop()

    async def fetch_one(code: str):
        async with sem:
            try:
                data = await loop.run_in_executor(
                    _executor, lambda: risk_inbox.get_holders_change(code))
                return code, data
            except Exception as e:
                logger.info("get_my_holders %s 失败: %s", code, str(e)[:60])
                return code, None

    results = await asyncio.gather(*[fetch_one(c) for c in codes])
    items = {code: data for code, data in results if data}
    return {"items": items}


# ═══════════════════════════════════════════════════════════
# 可分享报告链接（隐金额）
# ═══════════════════════════════════════════════════════════
from engine import share as share_mod


@router.post("/api/share")
async def create_share_link():
    """
    用上次诊断结果（_last_result）生成可分享链接，金额自动隐去。
    返回 {token, url} — 用户复制 URL 后发给朋友即可
    """
    if not _last_result:
        raise HTTPException(status_code=404, detail="请先执行诊断")
    loop = asyncio.get_event_loop()
    token = await loop.run_in_executor(
        _executor, lambda: share_mod.create_share(_last_result)
    )
    return {"token": token, "url": f"/share/{token}"}


@router.get("/share/{token}", response_class=HTMLResponse)
async def view_shared_report(token: str):
    """渲染已隐金额的报告页（自包含 HTML）"""
    rec = share_mod.get_share(token)
    if not rec:
        return HTMLResponse(
            "<html><body style='font-family:system-ui;padding:60px;text-align:center'>"
            "<h2 style='color:#6B7280'>该分享已过期或不存在</h2>"
            "<p style='color:#9CA3AF'>本工具生成的分享链接保留 30 天</p>"
            "</body></html>",
            status_code=404
        )
    from export.html_export import render_html
    try:
        html = render_html(rec["payload"])
        # 给 HTML 头部加分享标记
        banner = (
            '<div style="background:#FFF7EF;border-bottom:1px solid #F3D9C0;padding:12px 24px;'
            'font-size:13px;color:#7A5A41;text-align:center">'
            f'<strong>A 股牛牛 · 已分享报告</strong>  · token <code style="color:#EA580C">{token}</code>'
            ' · 金额信息已自动隐去 · 仅供参考不构成投资建议'
            '</div>'
        )
        # 尝试在 <body 后插入
        if "<body" in html:
            html = html.replace("<body>", "<body>" + banner, 1)
        else:
            html = banner + html
        return HTMLResponse(html)
    except Exception as e:
        logger.warning("分享渲染失败: %s", str(e)[:120])
        return HTMLResponse(f"<h1>报告渲染失败</h1><pre>{e}</pre>", status_code=500)


@router.get("/api/my/kline")
async def get_my_kline(codes: str = "", days: int = 30):
    """
    批量取代码的 N 日收盘价序列（用于「我的」页 sparkline）
    返回 { code: [{time:'YYYY-MM-DD', value: 收盘价}, ...] }
    并发上限 5，腾讯直连日线
    """
    codes_list = [c.strip() for c in codes.split(",") if c.strip()]
    if not codes_list:
        return {"items": {}}

    sem = asyncio.Semaphore(5)
    loop = asyncio.get_event_loop()

    async def fetch_one(code: str):
        async with sem:
            try:
                hist = await loop.run_in_executor(
                    _executor, lambda: df.hist_daily(code, days=days))
                if hist is None or hist.empty:
                    return code, []
                data = []
                for _, r in hist.iterrows():
                    date_val = r["date"]
                    if hasattr(date_val, "strftime"):
                        date_str = date_val.strftime("%Y-%m-%d")
                    else:
                        date_str = str(date_val)[:10]
                    try:
                        close_v = float(r["close"])
                    except (ValueError, TypeError):
                        continue
                    data.append({"time": date_str, "value": close_v})
                return code, data
            except Exception as e:
                logger.info("kline %s 失败: %s", code, str(e)[:60])
                return code, []

    results = await asyncio.gather(*[fetch_one(c) for c in codes_list])
    return {"items": {code: data for code, data in results}}
