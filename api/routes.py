"""
API 路由：
  POST /api/diagnose     — 主诊断接口
  GET  /api/export/html  — 导出 HTML 报告
  GET  /api/export/excel — 导出 Excel 报告
  GET  /api/export/pdf   — 导出 PDF 报告
"""
import asyncio
import time
import logging
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, Any, Tuple

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, HTMLResponse

from api.schemas import DiagnoseRequest, DiagnoseResponse
from engine import data_fetcher as df
from engine import diagnostics as diag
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
# 同一接口相邻调用最小间隔（秒）。fund_flow 实测必须 1s+ 才不被断连
_MIN_INTERVAL_PER_FIELD = {
    "fund_flow":  1.2,   # 东方财富资金流：250ms 仍然每次都断
    "hist":       0.6,   # EM 历史日线：常断连，给宽一点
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

    # 并发获取所有数据（每项 2 次重试 + 字段级缓存兜底）
    # timeout 给得宽松一点，因为 AkShare 几个接口 (roe/north/hist) 实测常需 15s+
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
