"""
五维诊断评分引擎。
每维返回 {score, stars, details, veto, veto_reason, errors}。
details 是列表，每项包含 metric/value/threshold/points/status/date，可展开溯源每分来源。
"""
from __future__ import annotations
import math
from typing import Optional, List, Dict, Any
from config import (
    WEIGHT_FUNDAMENTAL, WEIGHT_CAPITAL_FLOW, WEIGHT_TECHNICAL,
    WEIGHT_RISK, WEIGHT_LIQUIDITY, LOW_SCORE_WARN,
    PLEDGE_VETO_RATIO, PLEDGE_WARN_RATIO, PLEDGE_MILD_RATIO,
    GOODWILL_WARN_RATIO, GOODWILL_MILD_RATIO,
    RSI_OVERBOUGHT, RSI_OVERSOLD,
    LIQUIDITY_VETO_DAILY_WAN, LIQUIDITY_WARN_DAILY_WAN,
    LIQUIDITY_VETO_CIRC_YI,
)


def _clamp(v: float, lo=1.0, hi=5.0) -> float:
    return max(lo, min(hi, v))


def _to_stars(score: Optional[float]) -> float:
    if score is None:
        return 0.0
    return round(_clamp(score) * 2) / 2  # 0.5 星精度


def _detail(metric: str, value, threshold: str, points: float,
            status: str, date: Optional[str] = None,
            evidence: str = "medium") -> dict:
    """
    evidence: 数据证据强度（学自 Serenity 方法论）
      - "strong":  财报/官方公告/监管文件等硬数据（PE、ROE、营收等）
      - "medium":  技术指标、产业链统计、第三方数据（MACD、RSI、北向）
      - "weak":    资金流当日数据、龙虎榜、新闻情绪等软信号（可能噪声大）
    """
    return {
        "metric": metric,
        "value": value,
        "threshold": threshold,
        "points": round(points, 2),
        "status": status,   # "good" / "warn" / "fail" / "na"
        "date": date,
        "evidence": evidence,
    }


# ─────────────────────────────────────────────
# 1. 基本面
# ─────────────────────────────────────────────
def score_fundamental(pe_pb: dict, roe_data: dict,
                      industry_pe: Optional[dict] = None) -> dict:
    details: List[dict] = []
    errors: List[str] = []
    base = 3.0
    adj = 0.0

    # PE 历史分位
    if pe_pb.get("error"):
        errors.append(pe_pb["error"])
    pe_pct = pe_pb.get("pe_hist_pct")
    pe_val = pe_pb.get("pe")
    pe_date = pe_pb.get("date")
    if pe_pct is not None:
        if pe_pct < 20:
            pts = 1.0; st = "good"
        elif pe_pct < 40:
            pts = 0.5; st = "good"
        elif pe_pct < 60:
            pts = 0.0; st = "neutral"
        elif pe_pct < 80:
            pts = -0.5; st = "warn"
        else:
            pts = -1.0; st = "fail"
        adj += pts
        details.append(_detail("市盈率(PE)", f"{pe_val:.1f}" if pe_val else "N/A",
                                f"历史分位 {pe_pct}%（越低越便宜）", pts, st, pe_date, evidence="strong"))
    else:
        details.append(_detail("市盈率(PE)", "数据获取失败", "历史分位 <20%为佳", 0.0, "na", pe_date, evidence="strong"))

    # PB 历史分位
    pb_pct = pe_pb.get("pb_hist_pct")
    pb_val = pe_pb.get("pb")
    if pb_pct is not None:
        if pb_pct < 25:
            pts = 0.6; st = "good"
        elif pb_pct < 50:
            pts = 0.2; st = "good"
        elif pb_pct < 75:
            pts = -0.1; st = "neutral"
        else:
            pts = -0.6; st = "warn"
        adj += pts
        details.append(_detail("市净率(PB)", f"{pb_val:.2f}" if pb_val else "N/A",
                                f"历史分位 {pb_pct}%（越低越安全边际大）", pts, st, pe_date, evidence="strong"))
    else:
        details.append(_detail("市净率(PB)", "数据获取失败", "历史分位 <25%为佳", 0.0, "na", pe_date, evidence="strong"))

    # 行业 PE 对比（cninfo 巨潮接口，每日截面）
    if industry_pe:
        ipe_med = industry_pe.get("ind_pe_median")
        ipe_ratio = industry_pe.get("vs_median_ratio")
        ipe_pct = industry_pe.get("vs_median_pct")
        ipe_name = industry_pe.get("ind_name") or ""
        ipe_n = industry_pe.get("ind_companies") or 0
        if ipe_med and ipe_ratio:
            # 评分：< 0.7 倍便宜 / 0.7-1.3 中性 / > 1.3 偏贵
            if ipe_ratio < 0.7:
                pts = 0.6; st = "good"
            elif ipe_ratio < 1.0:
                pts = 0.2; st = "good"
            elif ipe_ratio < 1.3:
                pts = 0.0; st = "neutral"
            elif ipe_ratio < 2.0:
                pts = -0.4; st = "warn"
            else:
                pts = -0.8; st = "fail"
            adj += pts
            sign = "+" if ipe_pct >= 0 else ""
            details.append(_detail(
                "行业 PE 对比",
                f"行业中位 {ipe_med:.1f}（{ipe_name} {ipe_n} 家）个股 {sign}{ipe_pct:.0f}%",
                "< 行业 70% 便宜 / > 行业 130% 偏贵", pts, st,
                pe_date, evidence="medium"))
        elif industry_pe.get("error"):
            details.append(_detail("行业 PE 对比", industry_pe["error"],
                                    "需个股 PE + 行业归属", 0.0, "na", pe_date, evidence="medium"))

    # ROE
    if roe_data.get("error"):
        errors.append(roe_data["error"])
    roe = roe_data.get("roe")
    roe_date = roe_data.get("date")
    if roe is not None:
        if roe > 20:
            pts = 1.0; st = "good"
        elif roe > 15:
            pts = 0.5; st = "good"
        elif roe > 10:
            pts = 0.2; st = "neutral"
        elif roe > 5:
            pts = -0.2; st = "warn"
        elif roe > 0:
            pts = -0.5; st = "warn"
        else:
            pts = -1.0; st = "fail"
        adj += pts
        details.append(_detail("净资产收益率(ROE)", f"{roe:.1f}%",
                                ">20%优秀 / 10-20%良好 / <5%偏弱", pts, st, roe_date, evidence="strong"))
    else:
        details.append(_detail("净资产收益率(ROE)", "数据获取失败", ">20%为佳", 0.0, "na", roe_date, evidence="strong"))

    # 营收增速
    rev_g = roe_data.get("revenue_growth")
    if rev_g is not None:
        if rev_g > 30:
            pts = 0.8; st = "good"
        elif rev_g > 15:
            pts = 0.4; st = "good"
        elif rev_g > 0:
            pts = 0.0; st = "neutral"
        elif rev_g > -15:
            pts = -0.4; st = "warn"
        else:
            pts = -0.8; st = "fail"
        adj += pts
        details.append(_detail("营业收入同比增速", f"{rev_g:.1f}%",
                                ">15%成长 / 0-15%平稳 / 负增长预警", pts, st, roe_date, evidence="strong"))
    else:
        details.append(_detail("营业收入同比增速", "数据获取失败", ">15%为佳", 0.0, "na", roe_date, evidence="strong"))

    # 净利润增速
    pro_g = roe_data.get("profit_growth")
    if pro_g is not None:
        if pro_g > 30:
            pts = 0.8; st = "good"
        elif pro_g > 15:
            pts = 0.4; st = "good"
        elif pro_g > 0:
            pts = 0.0; st = "neutral"
        elif pro_g > -15:
            pts = -0.4; st = "warn"
        else:
            pts = -0.8; st = "fail"
        adj += pts
        details.append(_detail("净利润同比增速", f"{pro_g:.1f}%",
                                ">15%成长 / 0-15%平稳 / 负增长预警", pts, st, roe_date, evidence="strong"))
    else:
        details.append(_detail("净利润同比增速", "数据获取失败", ">15%为佳", 0.0, "na", roe_date, evidence="strong"))

    # 资产负债率
    dr = roe_data.get("debt_ratio")
    if dr is not None:
        if dr < 30:
            pts = 0.5; st = "good"
        elif dr < 50:
            pts = 0.2; st = "good"
        elif dr < 65:
            pts = 0.0; st = "neutral"
        elif dr < 80:
            pts = -0.5; st = "warn"
        else:
            pts = -1.0; st = "fail"
        adj += pts
        details.append(_detail("资产负债率", f"{dr:.1f}%",
                                "<30%安全 / 50-65%注意 / >80%高风险", pts, st, roe_date, evidence="strong"))
    else:
        details.append(_detail("资产负债率", "数据获取失败", "<50%为佳", 0.0, "na", roe_date, evidence="strong"))

    score = _clamp(base + adj)
    return {"score": score, "stars": _to_stars(score),
            "details": details, "veto": False, "veto_reason": None, "errors": errors}


# ─────────────────────────────────────────────
# 2. 资金面
# ─────────────────────────────────────────────
def score_capital_flow(fund: dict, lhb: dict, north: dict, margin: dict) -> dict:
    details: List[dict] = []
    errors: List[str] = []
    base = 3.0
    adj = 0.0

    # 主力净流入
    if fund.get("error"):
        errors.append(fund["error"])
    main_net = fund.get("main_net")
    if main_net is not None:
        main_wan = main_net / 10000
        if main_wan > 5000:
            pts = 1.0; st = "good"
        elif main_wan > 1000:
            pts = 0.5; st = "good"
        elif main_wan > -1000:
            pts = 0.0; st = "neutral"
        elif main_wan > -5000:
            pts = -0.5; st = "warn"
        else:
            pts = -1.0; st = "fail"
        adj += pts
        details.append(_detail("主力净流入(当日)", f"{main_wan:+,.0f}万元",
                                ">1000万流入积极 / <-1000万净流出预警", pts, st, fund.get("date"), evidence="weak"))
    else:
        details.append(_detail("主力净流入(当日)", "数据获取失败", ">0为佳", 0.0, "na", fund.get("date"), evidence="weak"))

    # 北向资金（最后一期持仓占A股比；接口数据可能滞后）
    if north.get("error"):
        errors.append(north["error"])
    hold_pct = north.get("hold_pct")
    if hold_pct is not None:
        if hold_pct > 5:
            pts = 0.5; st = "good"
        elif hold_pct > 1:
            pts = 0.3; st = "good"
        elif hold_pct > 0:
            pts = 0.1; st = "neutral"
        else:
            pts = 0.0; st = "neutral"
        adj += pts
        date_str = north.get("date") or ""
        stale_tag = "（数据滞后）" if north.get("stale") else ""
        details.append(_detail("北向资金持仓", f"占A股{hold_pct:.2f}%{stale_tag}",
                                "高持仓表示外资认可（含历史快照）",
                                pts, st, date_str))
    else:
        details.append(_detail("北向资金持仓", "未纳入沪深港通",
                                "标的未被外资覆盖", 0.0, "neutral", north.get("date")))

    # 龙虎榜（近3月统计）
    if lhb.get("error"):
        errors.append(lhb["error"])
    on_lhb = lhb.get("on_lhb", False)
    # 取最近一次上榜日期作为 date（dates 升序，最后一个最新）
    lhb_dates = lhb.get("dates") or []
    lhb_last_date = lhb_dates[-1] if lhb_dates else lhb.get("last_date")
    if on_lhb:
        pts = 0.3; st = "neutral"
        adj += pts
        dates_str = "、".join(lhb_dates) if lhb_dates else (lhb_last_date or "")
        details.append(_detail("近3月龙虎榜", f"已上榜({dates_str})" if dates_str else "已上榜",
                                "说明有游资/机构席位关注（可正可负）", pts, st, lhb_last_date, evidence="weak"))
    else:
        details.append(_detail("近3月龙虎榜", "未上榜", "不扣分", 0.0, "neutral", lhb_last_date, evidence="weak"))

    # 融资余额
    if margin.get("error"):
        errors.append(margin["error"])
    bal = margin.get("balance")
    if bal is not None:
        bal_wan = bal / 10000
        pts = 0.3; st = "neutral"  # 有融资余额本身为中性，需配合趋势
        adj += pts
        details.append(_detail("融资余额(最新)", f"{bal_wan:,.0f}万元",
                                "余额存在说明有杠杆资金关注", pts, st, margin.get("date"), evidence="weak"))
    elif margin.get("not_in_target"):
        # 接口正常，但这只股不在融资融券标的（新股或小盘）—— 这是正常状态，不扣分
        details.append(_detail("融资余额", "不在融资融券标的",
                                "无杠杆资金参与，无需扣分", 0.0, "neutral",
                                margin.get("date"), evidence="weak"))
    else:
        details.append(_detail("融资余额", "数据获取失败", "正向趋势为佳", 0.0, "na", margin.get("date"), evidence="weak"))

    score = _clamp(base + adj)
    return {"score": score, "stars": _to_stars(score),
            "details": details, "veto": False, "veto_reason": None, "errors": errors}


# ─────────────────────────────────────────────
# 3. 技术面
# ─────────────────────────────────────────────
def score_technical(tech: dict) -> dict:
    details: List[dict] = []
    errors: List[str] = []
    base = 3.0
    adj = 0.0

    if not tech:
        errors.append("历史价格数据获取失败，技术面无法评分")
        return {"score": 3.0, "stars": 3.0, "details": [], "veto": False,
                "veto_reason": None, "errors": errors}

    price = tech.get("price")
    ma20  = tech.get("ma20")
    ma60  = tech.get("ma60")
    dif   = tech.get("dif")
    dea   = tech.get("dea")
    macd  = tech.get("macd")
    rsi   = tech.get("rsi")
    r60   = tech.get("return_60d")
    today = tech.get("date")  # 来自 calc_technicals，最新 K 线日期

    # MA 趋势
    if price and ma20 and ma60:
        if price > ma20 and ma20 > ma60:
            pts = 1.0; st = "good"; desc = "多头排列"
        elif price > ma20 and ma20 <= ma60:
            pts = 0.3; st = "neutral"; desc = "价格上穿MA20但MA趋势未确认"
        elif price <= ma20 and ma20 > ma60:
            pts = -0.3; st = "warn"; desc = "价格跌破MA20"
        else:
            pts = -1.0; st = "fail"; desc = "空头排列"
        adj += pts
        details.append(_detail("均线趋势(MA20/60)", desc,
                                "多头排列为佳(价>MA20>MA60)", pts, st, today))
    else:
        details.append(_detail("均线趋势", "数据不足(需至少60日)", "多头排列为佳", 0.0, "na", today))

    # MACD
    if dif is not None and dea is not None:
        if dif > dea and (macd or 0) > 0:
            pts = 1.0; st = "good"; desc = f"金叉多头(DIF={dif:.3f}>DEA={dea:.3f})"
        elif dif > dea:
            pts = 0.5; st = "neutral"; desc = f"DIF>DEA但MACD柱负值(DIF={dif:.3f})"
        else:
            pts = -0.5; st = "warn"; desc = f"死叉(DIF={dif:.3f}<DEA={dea:.3f})"
        adj += pts
        details.append(_detail("MACD(12,26,9)", desc, "DIF>DEA金叉为佳", pts, st, today))
    else:
        details.append(_detail("MACD", "数据不足", "金叉为佳", 0.0, "na", today))

    # RSI
    if rsi is not None:
        if 40 <= rsi <= 60:
            pts = 0.3; st = "good"; desc = f"健康区间({rsi:.1f})"
        elif 30 <= rsi < 40:
            pts = 0.0; st = "neutral"; desc = f"接近超卖({rsi:.1f})"
        elif 60 < rsi <= RSI_OVERBOUGHT:
            pts = 0.0; st = "neutral"; desc = f"接近超买({rsi:.1f})"
        elif rsi < RSI_OVERSOLD:
            pts = -0.5; st = "warn"; desc = f"超卖({rsi:.1f}，短期风险)"
        else:
            pts = -0.8; st = "fail"; desc = f"超买({rsi:.1f}，回调风险)"
        adj += pts
        details.append(_detail(f"RSI(14)", desc,
                                "40-60健康 / <30超卖 / >70超买", pts, st, today))
    else:
        details.append(_detail("RSI(14)", "数据不足", "40-60为佳", 0.0, "na", today))

    # 近60日涨跌幅
    if r60 is not None:
        if r60 > 30:
            pts = 0.8; st = "good"
        elif r60 > 10:
            pts = 0.4; st = "good"
        elif r60 > 0:
            pts = 0.2; st = "neutral"
        elif r60 > -10:
            pts = -0.2; st = "neutral"
        elif r60 > -30:
            pts = -0.5; st = "warn"
        else:
            pts = -0.8; st = "fail"
        adj += pts
        details.append(_detail("近60日涨跌幅", f"{r60:+.1f}%",
                                ">10%强势 / <-10%弱势", pts, st, today))
    else:
        details.append(_detail("近60日涨跌幅", "数据不足", ">0%为佳", 0.0, "na", today))

    score = _clamp(base + adj)
    return {"score": score, "stars": _to_stars(score),
            "details": details, "veto": False, "veto_reason": None, "errors": errors}


# ─────────────────────────────────────────────
# 4. 风险面（含一票否决）
# ─────────────────────────────────────────────
def score_risk(name: str, pledge: dict, goodwill_ratio: Optional[float] = None,
               goodwill_date: Optional[str] = None) -> dict:
    details: List[dict] = []
    errors: List[str] = []
    base = 5.0
    adj = 0.0

    # ST / *ST 一票否决
    if "ST" in name.upper():
        reason = f"ST股票({name})，存在退市风险"
        return {"score": 0.0, "stars": 0.0, "details": [
            _detail("ST/退市风险", name, "ST类股票直接否决", -5.0, "fail", None, evidence="strong")
        ], "veto": True, "veto_reason": reason, "errors": errors}

    # 质押比例
    if pledge.get("error"):
        errors.append(pledge["error"])
    ratio = pledge.get("ratio")
    if ratio is not None:
        if ratio > PLEDGE_VETO_RATIO:
            reason = f"质押比例过高({ratio*100:.1f}%>80%)，存在强制平仓风险"
            return {"score": 0.0, "stars": 0.0, "details": [
                _detail("股权质押比例", f"{ratio*100:.1f}%", ">80%一票否决", -5.0, "fail",
                        pledge.get("date"))
            ], "veto": True, "veto_reason": reason, "errors": errors}
        elif ratio > PLEDGE_WARN_RATIO:
            pts = -1.5; st = "fail"
        elif ratio > PLEDGE_MILD_RATIO:
            pts = -0.8; st = "warn"
        else:
            pts = 0.0; st = "good"
        adj += pts
        details.append(_detail("股权质押比例", f"{ratio*100:.1f}%",
                                "<30%安全 / >50%高风险 / >80%否决", pts, st, pledge.get("date")))
    elif pledge.get("no_pledge"):
        details.append(_detail("股权质押比例", "无质押记录",
                                "无质押为最佳风险状态", 0.0, "good", pledge.get("date")))
    else:
        details.append(_detail("股权质押比例", "数据获取失败", "<50%为佳", 0.0, "na", pledge.get("date")))

    # 商誉占比（来自 EM emweb 资产负债表，含 7 天缓存）
    if goodwill_ratio is not None:
        if goodwill_ratio > GOODWILL_WARN_RATIO:
            pts = -1.0; st = "fail"
        elif goodwill_ratio > GOODWILL_MILD_RATIO:
            pts = -0.5; st = "warn"
        else:
            pts = 0.0; st = "good"
        adj += pts
        details.append(_detail("商誉/净资产占比", f"{goodwill_ratio*100:.2f}%",
                                "<15%安全 / >30%减值风险", pts, st,
                                goodwill_date, evidence="strong"))
    else:
        details.append(_detail("商誉/净资产占比", "数据获取失败",
                                "<30%为佳，需财报数据", 0.0, "na",
                                goodwill_date, evidence="strong"))

    score = _clamp(base + adj)
    return {"score": score, "stars": _to_stars(score),
            "details": details, "veto": False, "veto_reason": None, "errors": errors}


# ─────────────────────────────────────────────
# 5. 流动性（含一票否决）
# ─────────────────────────────────────────────
def score_liquidity(tech: dict, circ_cap: Optional[float]) -> dict:
    details: List[dict] = []
    errors: List[str] = []

    daily_wan = tech.get("daily_amount_wan") if tech else None
    avg_tr    = tech.get("avg_turnover") if tech else None
    circ_yi   = circ_cap / 1e8 if circ_cap else None  # 元 → 亿
    tech_date = (tech or {}).get("date")              # 技术维度数据日期

    # 流通市值否决
    if circ_yi is not None:
        if circ_yi < LIQUIDITY_VETO_CIRC_YI:
            reason = f"流通市值过小({circ_yi:.2f}亿<{LIQUIDITY_VETO_CIRC_YI}亿)，流动性不足"
            return {"score": 0.0, "stars": 0.0, "details": [
                _detail("流通市值", f"{circ_yi:.2f}亿元",
                        f">{LIQUIDITY_VETO_CIRC_YI}亿元才可配置", -5.0, "fail", tech_date, evidence="strong")
            ], "veto": True, "veto_reason": reason, "errors": errors}
        details.append(_detail("流通市值", f"{circ_yi:.2f}亿元",
                                f">{LIQUIDITY_VETO_CIRC_YI}亿为基础门槛", 0.0, "good", tech_date, evidence="strong"))
    else:
        errors.append("流通市值数据未获取")
        details.append(_detail("流通市值", "数据获取失败", f">{LIQUIDITY_VETO_CIRC_YI}亿为佳", 0.0, "na", tech_date, evidence="strong"))

    # 日均成交额否决
    if daily_wan is not None:
        if daily_wan < LIQUIDITY_VETO_DAILY_WAN:
            reason = f"日均成交额过低({daily_wan:.0f}万<{LIQUIDITY_VETO_DAILY_WAN}万)，交易流动性不足"
            return {"score": 0.0, "stars": 0.0, "details": [
                _detail("近60日日均成交额", f"{daily_wan:.0f}万元",
                        f">{LIQUIDITY_VETO_DAILY_WAN}万元才可配置", -5.0, "fail", tech_date)
            ], "veto": True, "veto_reason": reason, "errors": errors}

        if daily_wan > 50000:
            base = 5.0
        elif daily_wan > 10000:
            base = 4.0
        elif daily_wan > 5000:
            base = 3.5
        elif daily_wan > LIQUIDITY_WARN_DAILY_WAN:
            base = 3.0
        else:
            base = 2.0

        details.append(_detail("近60日日均成交额", f"{daily_wan:.0f}万元",
                                ">1亿为高流动性 / <2000万降权", 0.0, "good", tech_date))
    else:
        errors.append("日均成交额数据未获取")
        details.append(_detail("近60日日均成交额", "数据获取失败",
                                f">{LIQUIDITY_VETO_DAILY_WAN}万为基础门槛", 0.0, "na", tech_date))
        base = 3.0

    # 换手率修正
    tr_adj = 0.0
    if avg_tr is not None:
        if avg_tr < 0.3:
            tr_adj = -0.5; st = "warn"; desc = f"换手率极低({avg_tr:.2f}%)"
        elif avg_tr > 10:
            tr_adj = -0.3; st = "warn"; desc = f"换手率过高({avg_tr:.2f}%，可能炒作)"
        else:
            tr_adj = 0.0; st = "good"; desc = f"换手率正常({avg_tr:.2f}%)"
        details.append(_detail("近60日均换手率", desc, "0.3%-10%为正常区间", tr_adj, st, tech_date))
    else:
        details.append(_detail("近60日均换手率", "数据获取失败", "0.5%-5%为佳", 0.0, "na", tech_date))

    score = _clamp(base + tr_adj)
    return {"score": score, "stars": _to_stars(score),
            "details": details, "veto": False, "veto_reason": None, "errors": errors}


# ─────────────────────────────────────────────
# 综合诊断（整合五维）
# ─────────────────────────────────────────────
def composite(dims: dict) -> dict:
    weights = {
        "fundamental":  WEIGHT_FUNDAMENTAL,
        "capital_flow": WEIGHT_CAPITAL_FLOW,
        "technical":    WEIGHT_TECHNICAL,
        "risk":         WEIGHT_RISK,
        "liquidity":    WEIGHT_LIQUIDITY,
    }
    # 任一维度否决 → 整体否决
    for k, d in dims.items():
        if d.get("veto"):
            return {
                "score": 0.0, "stars": 0.0,
                "vetoed": True, "veto_reason": d["veto_reason"],
                "low_score_warning": False,
                "weights_applied": weights,
            }

    score = sum(dims[k]["score"] * weights[k] for k in weights)
    stars = _to_stars(score)
    return {
        "score": round(score, 2),
        "stars": stars,
        "vetoed": False,
        "veto_reason": None,
        "low_score_warning": score < LOW_SCORE_WARN,
        "weights_applied": weights,
    }
