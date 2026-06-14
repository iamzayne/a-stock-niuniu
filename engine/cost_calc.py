"""
交易成本与可执行清单计算。
"""
import math
from typing import List, Dict, Any, Optional
from config import (
    COMMISSION_RATE, COMMISSION_MIN,
    STAMP_DUTY_SELL, TRANSFER_FEE_SH,
)
from engine.data_fetcher import detect_market


def calc_buy_cost(price: float, shares: int, code: str) -> dict:
    """计算买入单笔交易成本（不含印花税，买入免征）。"""
    amount = price * shares
    commission = max(amount * COMMISSION_RATE, COMMISSION_MIN) if shares > 0 else 0
    transfer = amount * TRANSFER_FEE_SH if detect_market(code) == "sh" and shares > 0 else 0
    return {
        "amount": round(amount, 2),
        "commission": round(commission, 2),
        "transfer_fee": round(transfer, 2),
        "total_cost": round(amount + commission + transfer, 2),
    }


def build_buy_list(
    stocks: List[Dict[str, Any]],
    weights: Dict[str, float],
    total_capital: float,
) -> dict:
    """
    按权重计算每只股票的可执行清单。
    shares 向下取整到100股整数倍（A股最小买入单位100股）。
    """
    rows = []
    total_invested = 0.0
    total_fees = 0.0

    for s in stocks:
        code = s["code"]
        w = weights.get(code, 0.0)
        price = s.get("price")
        vetoed = s.get("vetoed", False)
        veto_reason = s.get("veto_reason")

        if vetoed or w == 0 or not price or price <= 0:
            rows.append({
                "code": code,
                "name": s.get("name", code),
                "weight": 0.0,
                "target_amount": 0.0,
                "shares": 0,
                "actual_amount": 0.0,
                "commission": 0.0,
                "transfer_fee": 0.0,
                "total_cost": 0.0,
                "note": veto_reason or ("被否决" if vetoed else "无价格数据"),
            })
            continue

        target = total_capital * w
        # 向下取整到100股整数倍
        shares = int(math.floor(target / price / 100)) * 100
        if shares < 100:
            # 不足1手，记录为 0 并给提示
            rows.append({
                "code": code,
                "name": s.get("name", code),
                "weight": round(w, 4),
                "target_amount": round(target, 2),
                "shares": 0,
                "actual_amount": 0.0,
                "commission": 0.0,
                "transfer_fee": 0.0,
                "total_cost": 0.0,
                "note": f"目标金额不足1手(100股需{price*100:,.0f}元)",
            })
            continue

        cost = calc_buy_cost(price, shares, code)
        total_invested += cost["total_cost"]
        total_fees += cost["commission"] + cost["transfer_fee"]

        rows.append({
            "code": code,
            "name": s.get("name", code),
            "weight": round(w, 4),
            "target_amount": round(target, 2),
            "shares": shares,
            "actual_amount": cost["amount"],
            "commission": cost["commission"],
            "transfer_fee": cost["transfer_fee"],
            "total_cost": cost["total_cost"],
            "note": None,
        })

    remaining = round(total_capital - total_invested, 2)

    return {
        "rows": rows,
        "total_invested": round(total_invested, 2),
        "total_fees": round(total_fees, 2),
        "remaining_cash": remaining,
    }
