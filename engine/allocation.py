"""
三套仓位分配方案。
输入：股票诊断结果列表（含 vetoed / composite_score / std60）。
输出：各方案的权重字典 {code: weight}，被否决股票权重为 0。
"""
from typing import List, Dict, Any, Optional
import numpy as np


SCHEME_META = {
    "equal": {
        "name": "等权重",
        "description": "对所有通过筛选的股票分配相同权重，不依赖个股判断。",
        "applicable": "对各票把握程度相近，或作为基准方案时使用。",
    },
    "risk_weighted": {
        "name": "风险加权",
        "description": "以近60日收益率标准差的倒数归一化，波动率高的票少配资金。",
        "applicable": "希望控制组合波动率，适合风险偏好较低的情形。",
    },
    "score_weighted": {
        "name": "评分加权",
        "description": "以五维综合星级归一化，质地好的票多配资金。",
        "applicable": "对综合评分有信心，希望向高评分票集中仓位时使用。",
    },
}


def _normalize(vals: List[float]) -> List[float]:
    total = sum(vals)
    if total == 0:
        n = len(vals)
        return [1.0 / n] * n if n > 0 else []
    return [v / total for v in vals]


_DEPTH_MAX_WEIGHT = {
    "shallow": 0.10,
    "medium":  0.20,
    "deep":    0.30,
}

# 研究深度对整体激进度的影响（在大盘系数基础上的乘子）
# 浅 = 放心保守，整体仓位 × 0.65
# 中 = 默认（用大盘系数原值）
# 深 = 有底气更进取，整体仓位 × 1.40（但封顶 0.95）
_DEPTH_AGGRESSION = {
    "shallow": 0.65,
    "medium":  1.00,
    "deep":    1.40,
}


# ─────────────────────────────────────────────
# 个股微观信号 → 权重乘子
# 输入完整 stock dict（含 dimensions / catalysts / rating / 综合评分），
# 输出 0.0 - 1.5 的乘子。> 1 = 加仓，< 1 = 减仓，= 0 = 不要持有。
# ─────────────────────────────────────────────
def stock_signal_multiplier(stock: dict) -> dict:
    """
    返回 {multiplier, reasons[]}
    reasons 列出加成/减成的具体原因（用于前端展示）
    """
    mult = 1.0
    reasons = []

    # 被否决直接为 0
    if stock.get("vetoed"):
        return {"multiplier": 0.0, "reasons": ["⛔ 已否决"]}

    # 1. 综合评分（核心）
    stars = stock.get("composite_stars") or 0
    if stars >= 4.5:
        mult *= 1.25; reasons.append(f"⭐ 综合 {stars:.1f} 星(+25%)")
    elif stars >= 4.0:
        mult *= 1.15; reasons.append(f"⭐ 综合 {stars:.1f} 星(+15%)")
    elif stars >= 3.0:
        pass    # 中性
    elif stars >= 2.5:
        mult *= 0.85; reasons.append(f"⚠ 综合 {stars:.1f} 星(-15%)")
    else:
        mult *= 0.50; reasons.append(f"⚠ 综合 {stars:.1f} 星(-50%)")

    # 2. 资金面：主力净流入
    dims = stock.get("dimensions") or {}
    cap_flow = dims.get("capital_flow") or {}
    # 从 details 里找主力净流入
    for d in (cap_flow.get("details") or []):
        if "主力净流入" in str(d.get("metric", "")):
            val = str(d.get("value", ""))
            # 数值在文本里："+5234 万元" 或 "-1000 万元"
            import re
            m = re.search(r"([+\-]?[\d,]+)\s*万", val.replace(",", ""))
            if m:
                try:
                    wan = float(m.group(1).replace(",", ""))
                    if wan > 5000:
                        mult *= 1.10; reasons.append(f"💰 主力净流入 {wan/10000:+.1f}亿(+10%)")
                    elif wan < -5000:
                        mult *= 0.85; reasons.append(f"💰 主力净流出 {wan/10000:+.1f}亿(-15%)")
                except ValueError:
                    pass
            break

    # 3. 催化剂事件
    cat = stock.get("catalysts") or {}
    counts = cat.get("counts") or {}
    if counts.get("warning", 0) > 0:
        mult *= 0.70
        reasons.append(f"🚨 {counts['warning']} 条风险公告(-30%)")
    if counts.get("earnings", 0) > 0 or counts.get("operations", 0) > 0:
        good_n = counts.get("earnings", 0) + counts.get("operations", 0)
        mult *= 1.08
        reasons.append(f"📈 {good_n} 条业绩/经营利好(+8%)")
    if counts.get("shareholding", 0) > 0:
        # 增减持本身中性，但有 = 弱催化
        mult *= 1.03

    # 4. 研报上行空间
    rating = stock.get("rating") or {}
    target_avg = rating.get("target_avg")
    price = stock.get("price")
    if target_avg and price:
        upside = (target_avg - price) / price * 100
        if upside > 30:
            mult *= 1.15; reasons.append(f"🎯 一致目标上行 +{upside:.0f}%(+15%)")
        elif upside > 15:
            mult *= 1.08; reasons.append(f"🎯 一致目标上行 +{upside:.0f}%(+8%)")
        elif upside < -10:
            mult *= 0.90; reasons.append(f"🎯 一致目标下行 {upside:.0f}%(-10%)")

    # 5. 低分警告
    if stock.get("low_score_warning"):
        mult *= 0.90
        reasons.append("⚠ 建议下调标记(-10%)")

    # clamp 防止极端
    mult = max(0.30, min(1.60, mult))

    return {"multiplier": round(mult, 3), "reasons": reasons}


def _apply_depth_caps(weights: Dict[str, float], depths: Dict[str, str]) -> Dict[str, float]:
    """
    按"研究深度→仓位上限"约束 redistribute 权重。
    被截掉的部分按比例分给其它未达上限的股；如果所有股都达上限，剩余即为机动现金，不归 0 但总和 < 1。
    """
    if not weights or not depths:
        return weights
    caps = {c: _DEPTH_MAX_WEIGHT.get(depths.get(c, "medium"), 0.20) for c in weights}

    w = dict(weights)
    for _ in range(20):  # 最多迭代 20 次收敛
        overflow = 0.0
        free_codes = []
        for c, val in w.items():
            cap = caps[c]
            if val > cap + 1e-9:
                overflow += val - cap
                w[c] = cap
            elif val < cap - 1e-9 and val > 0:
                free_codes.append(c)
        if overflow < 1e-6 or not free_codes:
            break
        # 把溢出量按当前权重比例分给未达上限的股
        free_total = sum(w[c] for c in free_codes)
        if free_total <= 0:
            break
        for c in free_codes:
            add = overflow * (w[c] / free_total)
            new_val = w[c] + add
            cap = caps[c]
            w[c] = min(new_val, cap)
    return w


def calc_weights(
    stocks: List[Dict[str, Any]],
    research_depths: Optional[Dict[str, str]] = None,
    market_coef: float = 1.0,
    apply_stock_signals: bool = False,
) -> Dict[str, Dict[str, float]]:
    """
    返回 {"equal": {code: w}, "risk_weighted": {code: w}, "score_weighted": {code: w}}
    被否决的股票权重为 0。单只股票时三套均 100%。

    research_depths: {code: "shallow|medium|deep"} 可选；提供则按研究深度对每只股施加仓位上限
    market_coef: 大盘系数（0-1），缩放最终总仓位
    apply_stock_signals: True 时根据 stock_signal_multiplier 调整每只股权重
    """
    active = [s for s in stocks if not s.get("vetoed")]
    vetoed = [s for s in stocks if s.get("vetoed")]

    result: Dict[str, Dict[str, float]] = {k: {} for k in SCHEME_META}

    # 否决的股票全部为 0
    for s in vetoed:
        for k in result:
            result[k][s["code"]] = 0.0

    if not active:
        return result

    codes = [s["code"] for s in active]

    # 1. 等权重
    n = len(active)
    eq = {c: 1.0 / n for c in codes}
    result["equal"].update(eq)

    # 2. 风险加权（波动率倒数）
    stds = []
    for s in active:
        std = s.get("std60")
        if std and std > 0:
            stds.append(std)
        else:
            stds.append(0.02)   # 缺失时用 2% 日波动率作为保守估计
    inv_stds = [1.0 / v for v in stds]
    rw = _normalize(inv_stds)
    result["risk_weighted"].update({c: w for c, w in zip(codes, rw)})

    # 3. 评分加权
    scores = [max(s.get("composite_score", 1.0), 0.1) for s in active]
    sw = _normalize(scores)
    result["score_weighted"].update({c: w for c, w in zip(codes, sw)})

    # 4. 个股微观信号修正（在乘以大盘系数之前）
    # 这一步会改变股之间的相对比例：高分股权重升，低分/有风险股权重降
    if apply_stock_signals:
        signals = {s["code"]: stock_signal_multiplier(s)["multiplier"] for s in active}
        for key in result:
            adjusted = {c: result[key][c] * signals.get(c, 1.0) for c in codes}
            # 重新归一化（让相对比例保留，总和回到 1.0）
            renorm = _normalize(list(adjusted.values()))
            for c, w in zip(codes, renorm):
                result[key][c] = w

    # 5. 大盘系数 × 研究深度激进度 — 缩放总仓位
    # 浅档：market_coef × 0.65（保守）  / 中档 × 1.00 / 深档 × 1.40（最高封顶 0.95）
    aggression = 1.0
    if research_depths:
        # 当前 routes.py 是"全员同档"调用，取任一档即可
        sample_depth = next(iter(research_depths.values()), "medium")
        aggression = _DEPTH_AGGRESSION.get(sample_depth, 1.0)
    effective_coef = max(0.05, min(0.95, market_coef * aggression))
    if effective_coef < 1.0 - 1e-9:
        for key in result:
            for c in codes:
                result[key][c] *= effective_coef

    # 6. 研究深度上限 — 单股不超 cap
    # 重要：这一步**不再重分配**溢出，超出部分自然变成现金
    # 否则会让总仓位回升超过 market_coef 的设计上限
    if research_depths:
        for key in result:
            for c in codes:
                cap = _DEPTH_MAX_WEIGHT.get(research_depths.get(c, "medium"), 0.20)
                if result[key][c] > cap:
                    result[key][c] = cap

    return result
