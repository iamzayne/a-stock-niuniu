"""
LLM 文字点评 — 两套 prompt：
  · portfolio 模式（资产配置页）：180-220 字，组合视角
  · deep      模式（诊股页）   ：350-450 字，三段式，注入新闻/财报趋势/机构评级上下文
base_url / api_key / model 全部从 config.py 读取，可随时换服务商。
"""
import asyncio
import logging
from typing import Dict, Any, Optional

import httpx

from config import LLM_BASE_URL, LLM_API_KEY, LLM_MODEL, LLM_TIMEOUT

logger = logging.getLogger(__name__)

FALLBACK = "点评生成失败，请参考上方指标。"

DISCLAIMER = (
    "以上为基于公开数据的量化参考，非投资建议，不保证数据准确性与时效，"
    "使用者自行承担决策风险。"
)

# ─────────────────────────────────────────────
# 两套 SYSTEM PROMPT
# ─────────────────────────────────────────────
SYSTEM_PROMPT_PORTFOLIO = (
    "你是一名专业的量化分析辅助工具。请根据用户提供的股票诊断数据，"
    "用 180-220 字的中文生成一段客观点评，覆盖该票当前质地、在组合中可能扮演的角色和需注意的风险。"
    "硬性要求："
    "1. 基于下方提供的指标进行点评；个别指标显示「数据未获取」时可忽略，**不要**反复列举数据缺失情况； "
    "2. 不得出现「建议买入」「建议卖出」「建议持有」「建议加仓/减仓」等具体操作指导； "
    "3. 语气克制、客观、以数据为依据，不掺杂主观情绪； "
    "4. 直接输出一段连续正文，不要标题、不要分段、不要前后客套。"
)

SYSTEM_PROMPT_DEEP = (
    "你是一名专业的量化分析辅助工具。请根据用户提供的股票诊断数据 + 近期新闻 + 财报趋势 + 机构评级，"
    "生成一段 450-550 字的深度点评。**必须分四段**："
    "①「质地速览」40-60 字：用一两句话概括五维（基本面 / 资金面 / 技术面 / 风险面 / 流动性）整体印象，"
    "  涉及具体数值； "
    "②「核心矛盾与时间窗口」150-200 字：找出当前最值得讨论的 1-2 个分歧点（例如「营收高增但净利下滑」"
    "  「技术面强但估值偏贵」「机构一致看多但北向减仓」等），结合近期新闻或财报趋势加以佐证； "
    "③「需要持续观察的三个指标」100-130 字：列出 3 条具体的观察指标（必须可量化，如「下个季度毛利率」「主力净流入趋势」等）； "
    "④「反方表 / 证伪条件」120-160 字（学自 Serenity 方法论的反方思维）：**必须**列出 3 条**具体的证伪条件**——"
    "  即「如果出现 X 现象，则当前正向论点应被推翻」。例如「若下季度 ROE 跌破 8% 则盈利能力论点失效」"
    "  「若毛利率连续两季下滑超 3pp 则护城河论点失效」「若主力净流入连续 10 个交易日为负则资金面论点失效」。"
    "  禁止泛泛说「系统性风险」或「政策风险」——必须给具体数字、具体阈值、具体时间。 "
    "硬性要求："
    "a. 四段连续输出，不带数字编号或小标题，仅靠语言连接体现段落分隔；段落之间用 \\n\\n 换行； "
    "b. 不得出现「建议买入」「建议卖出」「建议持有」「建议加仓/减仓」等任何操作指导； "
    "c. 个别指标显示「数据未获取」时忽略，**不要**列举缺失项； "
    "d. 客观克制、以数据为依据；第④段是核心差异化要求，不可省略也不可笼统。"
)


def _is_failed(v: Any) -> bool:
    if v is None:
        return True
    s = str(v)
    return any(k in s for k in ("数据获取失败", "数据不足", "数据未获取", "N/A", "未获取"))


def _format_dims(stock: Dict[str, Any]) -> str:
    """五维评分细节文本化。"""
    dim_labels = [
        ("fundamental", "基本面"),
        ("capital_flow", "资金面"),
        ("technical",   "技术面"),
        ("risk",        "风险面"),
        ("liquidity",   "流动性"),
    ]
    dims = stock.get("dimensions") or {}
    sections = []
    for key, label in dim_labels:
        dim = dims.get(key) or {}
        stars = dim.get("stars", "N/A")
        valid = [r for r in (dim.get("details") or [])
                 if not _is_failed(r.get("value")) and r.get("status") != "na"]
        if not valid:
            continue
        body = "\n".join(
            f"  - {r['metric']}: {r['value']}（{r.get('points',0):+.1f}分）"
            for r in valid
        )
        sections.append(f"[{label} {stars}星]\n{body}")
    return "\n\n".join(sections) if sections else "（无足够有效指标）"


def _format_news(news: Optional[dict]) -> str:
    if not news or not news.get("items"):
        return ""
    lines = ["[近期新闻]"]
    for n in news["items"][:5]:
        title = n.get("title", "")
        brief = n.get("brief", "")
        time_str = n.get("time", "")
        lines.append(f"  - {time_str}  {title}  {('· ' + brief) if brief else ''}")
    return "\n".join(lines)


def _format_trend(trend: Optional[dict]) -> str:
    if not trend or not trend.get("trend"):
        return ""
    lines = ["[近 5 期财报趋势（最早→最新）]"]
    for q in trend["trend"]:
        period = q.get("period", "")
        rev = q.get("revenue", "")
        rev_yoy = q.get("revenue_yoy", "")
        pro = q.get("profit", "")
        pro_yoy = q.get("profit_yoy", "")
        lines.append(f"  - {period}: 营收 {rev} ({rev_yoy}); 净利 {pro} ({pro_yoy})")
    return "\n".join(lines)


def _format_rating(rating: Optional[dict]) -> str:
    if not rating:
        return ""
    consensus = rating.get("consensus") or {}
    items = rating.get("items") or []
    lines = []
    if consensus and consensus.get("total"):
        b = consensus.get("bullish", 0)
        n = consensus.get("neutral", 0)
        s = consensus.get("bearish", 0)
        lines.append(f"[机构一致预期] 近 30 条评级中：买入/增持 {b} 家，中性/持有 {n} 家，"
                     f"减持/卖出 {s} 家")
    if items:
        lines.append("[最近 5 条机构评级]")
        for it in items:
            tgt = it.get("target", "")
            tgt_str = f"目标价 {tgt}" if tgt and tgt != "nan" else ""
            lines.append(
                f"  - {it.get('date','')}  {it.get('institute','')}  "
                f"{it.get('rating','')}  {tgt_str}"
            )
    return "\n".join(lines)


def _build_prompt(stock: Dict[str, Any],
                  mode: str = "portfolio",
                  context: Optional[Dict[str, Any]] = None) -> str:
    """构造 user prompt。"""
    composite = stock.get("composite_stars", "N/A")
    veto = f"\n【一票否决】原因：{stock.get('veto_reason')}" if stock.get("vetoed") else ""

    parts = [
        f"股票：{stock.get('name','')}（{stock.get('code','')}）",
        f"当前价格：{stock.get('price','N/A')} 元",
        f"综合星级：{composite} 星{veto}",
        "",
        _format_dims(stock),
    ]

    if mode == "deep" and context:
        for fn, key in [(_format_news, "news"),
                         (_format_trend, "earnings_trend"),
                         (_format_rating, "rating")]:
            block = fn(context.get(key))
            if block:
                parts.append("")
                parts.append(block)

    if mode == "deep":
        tail = ("\n请按三段式生成点评（350-450 字，中文，无操作建议）："
                "\n第一段：质地速览；第二段：核心矛盾 + 时间窗口；第三段：3 个观察指标 + 风险提示。")
    else:
        tail = "\n\n请生成 180-220 字的客观点评（中文，单段，无操作建议）："

    return "\n".join(parts) + tail


async def _call_llm(prompt: str, system_prompt: str,
                     max_tokens: int = 1000) -> str:
    headers = {
        "Authorization": f"Bearer {LLM_API_KEY}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": LLM_MODEL,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user",   "content": prompt},
        ],
        "max_tokens": max_tokens,
        "temperature": 0.3,
    }
    async with httpx.AsyncClient(timeout=LLM_TIMEOUT) as client:
        resp = await client.post(
            f"{LLM_BASE_URL.rstrip('/')}/chat/completions",
            json=payload, headers=headers,
        )
        resp.raise_for_status()
        return resp.json()["choices"][0]["message"]["content"].strip()


async def generate_for_stock(stock: Dict[str, Any],
                              mode: str = "portfolio",
                              context: Optional[Dict[str, Any]] = None
                              ) -> Dict[str, Any]:
    try:
        prompt = _build_prompt(stock, mode=mode, context=context)
        system = SYSTEM_PROMPT_DEEP if mode == "deep" else SYSTEM_PROMPT_PORTFOLIO
        max_tokens = 1600 if mode == "deep" else 800
        text = await _call_llm(prompt, system, max_tokens=max_tokens)
        return {"code": stock["code"], "commentary": text, "error": None}
    except Exception as e:
        logger.warning("LLM 点评生成失败 %s: %s", stock.get("code"), str(e)[:80])
        return {"code": stock["code"], "commentary": FALLBACK, "error": str(e)[:80]}


async def batch_commentary(stocks: list) -> Dict[str, str]:
    """并发生成所有股票的点评，返回 {code: commentary_text}"""
    tasks = [generate_for_stock(s) for s in stocks]
    results = await asyncio.gather(*tasks, return_exceptions=True)
    out = {}
    for r in results:
        if isinstance(r, Exception):
            continue
        out[r["code"]] = r["commentary"]
    return out


# ─────────────────────────────────────────────
# 复盘看板 · 一句话总结
# ─────────────────────────────────────────────
SYSTEM_PROMPT_REVIEW = (
    "你是 A 股盘后复盘助手。基于用户提供的大盘 / 板块 / 北向 / 涨停连板 / 龙虎榜 / 用户持仓异动等数据，"
    "用 110-160 字中文输出客观摘要 + 1 条偏启发性的提醒。"
    "硬性要求："
    "①只描述客观事实和合理推理，不推荐买卖（绝不能写「买入」「卖出」「建议持有」「建议加仓」「建议减仓」等任何决策语句）；"
    "②可以用「需关注 X 风险」「板块 Y 走弱」「主力短期承压」这种偏启发的语气；"
    "③重点是用户的持仓/自选项中跑赢/跑输板块的表现，以及大盘整体情绪温度；"
    "④禁用嵌套双引号——用 「」 中文引号代替；"
    "⑤**输出纯文本，不要 markdown 加粗、不要小标题、不要 emoji**；不要重复罗列数字，要做提炼；"
    "⑥结尾不要写「以上分析仅供参考」之类的免责，外层已加。"
)


def _fmt_pct(v):
    if v is None:
        return "—"
    sign = "+" if v > 0 else ("−" if v < 0 else "")
    return f"{sign}{abs(v):.2f}%"


def _build_review_prompt(payload: Dict[str, Any]) -> str:
    """把 dashboard payload 组装成简洁 prompt。"""
    parts = [f"今日复盘数据（{payload.get('trading_date') or '今日'}）："]

    idx = payload.get("indices") or []
    if idx:
        idx_str = " / ".join(f"{x['name']} {_fmt_pct(x.get('change_pct'))}" for x in idx)
        parts.append(f"大盘：{idx_str}")

    b = payload.get("breadth") or {}
    if b:
        parts.append(
            f"涨跌：上 {b.get('up','—')} / 跌 {b.get('down','—')} / "
            f"涨停 {b.get('limit_up','—')} / 跌停 {b.get('limit_down','—')} / "
            f"活跃度 {b.get('activity','—')}"
        )

    zt = payload.get("zt_pool") or {}
    zb = payload.get("zb_pool") or {}
    emo_parts = []
    if zt.get("max_streak") is not None:
        emo_parts.append(f"最高连板 {zt['max_streak']} 板")
    if zb.get("count") is not None:
        rate = zb.get("blow_rate")
        emo_parts.append(
            f"炸板 {zb['count']} 只" + (f"(率 {rate:.1f}%)" if rate is not None else "")
        )
    if emo_parts:
        parts.append("情绪:" + " · ".join(emo_parts))

    n = payload.get("north_flow") or {}
    if n.get("total_net") is not None:
        parts.append(
            f"北向:合计 {n['total_net']:+.2f} 亿"
            f"(沪 {n.get('shgt_net',0):+.2f} / 深 {n.get('szgt_net',0):+.2f})"
        )

    sec = payload.get("sectors") or {}
    if sec.get("top_up"):
        ups = " · ".join(f"{x['name']}{_fmt_pct(x.get('change_pct'))}" for x in sec["top_up"][:3])
        parts.append(f"涨幅板块：{ups}")
    if sec.get("top_down"):
        downs = " · ".join(f"{x['name']}{_fmt_pct(x.get('change_pct'))}" for x in sec["top_down"][:3])
        parts.append(f"跌幅板块：{downs}")

    lhb = payload.get("lhb") or {}
    if lhb.get("top"):
        lhb_str = " · ".join(
            f"{x['name']}(净买 {(x.get('net_buy') or 0)/1e8:+.1f}亿)"
            for x in lhb["top"][:3]
        )
        parts.append(f"龙虎榜热点：{lhb_str}")

    mv = payload.get("my_movers") or {}
    movers = mv.get("items") or []
    if movers:
        my_str = " · ".join(
            f"{m.get('name') or m['code']}({m.get('industry','')} {_fmt_pct(m.get('change_pct'))}"
            + (",持仓" if m.get("is_held") else ",自选")
            + ")"
            for m in movers
        )
        parts.append(f"你的关注：{my_str}")
    else:
        parts.append("你的关注：尚未添加自选/持仓")

    parts.append("请按系统提示，输出 110-160 字客观摘要 + 1 条偏启发性提醒。")
    return "\n".join(parts)


async def generate_review_summary(payload: Dict[str, Any]) -> Dict[str, Any]:
    """给复盘 payload 生成一句话总结。返回 {summary, error}。"""
    try:
        prompt = _build_review_prompt(payload)
        text = await _call_llm(prompt, SYSTEM_PROMPT_REVIEW, max_tokens=600)
        text = text.replace("**", "").replace("__", "").strip()
        return {"summary": text, "error": None}
    except Exception as e:
        logger.warning("review summary 生成失败: %s", str(e)[:120])
        return {"summary": "", "error": str(e)[:200]}
