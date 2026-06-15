from __future__ import annotations
from typing import List, Optional, Dict, Any
from pydantic import BaseModel, field_validator


class DiagnoseRequest(BaseModel):
    stock_codes: List[str]
    total_capital: Optional[float] = None   # 诊股页可不传，仅做评分不做分配

    @field_validator("stock_codes")
    @classmethod
    def at_least_one(cls, v):
        codes = [c.strip() for c in v if c.strip()]
        if not codes:
            raise ValueError("至少需要一只股票代码")
        return codes

    @field_validator("total_capital")
    @classmethod
    def positive_capital(cls, v):
        if v is None:
            return None
        if v <= 0:
            raise ValueError("总资金必须大于0")
        return v


class DetailItem(BaseModel):
    metric: str
    value: Any
    threshold: str
    points: float
    status: str          # "good" / "warn" / "fail" / "na" / "neutral"
    date: Optional[str]
    evidence: Optional[str] = "medium"   # 证据强度：strong/medium/weak（Serenity 方法论）


class DimensionResult(BaseModel):
    score: float
    stars: float
    details: List[DetailItem]
    veto: bool
    veto_reason: Optional[str]
    errors: List[str]


class StockDiagnosis(BaseModel):
    code: str
    name: str
    price: Optional[float]
    price_date: Optional[str]
    circ_cap: Optional[float]   # 元
    std60: Optional[float]      # 近60日日收益率标准差
    dimensions: Dict[str, DimensionResult]
    composite_score: float
    composite_stars: float
    vetoed: bool
    veto_reason: Optional[str]
    low_score_warning: bool
    # 催化剂 / 研报 / 产业链 / 商誉 — 两种模式都返回
    catalysts: Optional[Dict[str, Any]] = None    # {items, counts, error}
    rating: Optional[Dict[str, Any]] = None       # {items, consensus, target_avg, ...}
    industry: Optional[Dict[str, Any]] = None     # {industry, chain_position, chain_label, ...}
    signal: Optional[Dict[str, Any]] = None       # {multiplier, reasons[]} 个股微观信号
    commentary: Optional[str]
    commentary_error: Optional[str]
    fetch_error: Optional[str]   # 整体数据获取失败时的错误


class BuyListRow(BaseModel):
    code: str
    name: str
    weight: float
    target_amount: float
    shares: int
    actual_amount: float
    commission: float
    transfer_fee: float
    total_cost: float
    note: Optional[str]


class BuyListSummary(BaseModel):
    total_invested: float
    total_fees: float
    remaining_cash: float


class SchemeResult(BaseModel):
    scheme_key: str
    name: str
    description: str
    applicable: str
    buy_list: List[BuyListRow]
    summary: BuyListSummary
    # 三档并行：浅/中/深 各自加 cap 后的买入清单与汇总
    by_depth: Optional[Dict[str, Dict[str, Any]]] = None


class AllocationResult(BaseModel):
    weights_used: Dict[str, float]
    schemes: Dict[str, SchemeResult]
    market: Optional[Dict[str, Any]] = None       # 大盘信号 {coef, pe_pct, rsi, verdict, ...}


class DiagnoseResponse(BaseModel):
    generated_at: str
    data_date: str
    total_capital: Optional[float] = None     # 诊股页为 None
    stock_count: int
    passed_count: int
    vetoed_count: int
    stocks: List[StockDiagnosis]
    allocation: Optional[AllocationResult] = None   # 无资金时为 None


# ─────────────────────────────────────────────
# 持仓 / 自选股
# ─────────────────────────────────────────────
class HoldingAdd(BaseModel):
    code: str
    type: str   # 'watchlist' or 'portfolio'
    cost_price: Optional[float] = None
    shares: Optional[int] = None
    notes: Optional[str] = None              # 看好它什么
    sell_conditions: Optional[str] = None    # 什么情况清仓
    target_price: Optional[float] = None     # 目标价
    target_pct: Optional[float] = None       # 目标涨幅 %

    @field_validator("code")
    @classmethod
    def _code_non_empty(cls, v):
        v = (v or "").strip()
        if not v:
            raise ValueError("股票代码不能为空")
        return v

    @field_validator("type")
    @classmethod
    def _type_valid(cls, v):
        if v not in ("watchlist", "portfolio"):
            raise ValueError("type 必须是 watchlist 或 portfolio")
        return v


class HoldingUpdate(BaseModel):
    cost_price: Optional[float] = None
    shares: Optional[int] = None
    notes: Optional[str] = None
    sell_conditions: Optional[str] = None
    target_price: Optional[float] = None
    target_pct: Optional[float] = None


class TradeRequest(BaseModel):
    code: str
    action: str   # 'buy' or 'sell'
    price: float
    shares: int

    @field_validator("code")
    @classmethod
    def _code_non_empty(cls, v):
        v = (v or "").strip()
        if not v:
            raise ValueError("股票代码不能为空")
        return v

    @field_validator("action")
    @classmethod
    def _action_valid(cls, v):
        if v not in ("buy", "sell"):
            raise ValueError("action 必须是 buy 或 sell")
        return v

    @field_validator("price")
    @classmethod
    def _price_positive(cls, v):
        if v <= 0:
            raise ValueError("价格必须大于 0")
        return v

    @field_validator("shares")
    @classmethod
    def _shares_positive(cls, v):
        if v <= 0:
            raise ValueError("股数必须大于 0")
        return v


# ─────────────────────────────────────────────
# 交易流水（手动补录历史用）
# 注意：和 TradeRequest 的差别 —
#   TradeRequest 走 /api/my/trade，**会**改 holdings
#   TransactionAdd 走 /api/my/transactions，**只**插入流水，要用户显式点"从流水重算"才同步
# ─────────────────────────────────────────────
class TransactionAdd(BaseModel):
    code: str
    action: str   # 'buy' or 'sell'
    price: float
    shares: int
    trade_date: Optional[str] = None   # YYYY-MM-DD，留空 = 今天
    fee: Optional[float] = 0.0
    notes: Optional[str] = None

    @field_validator("code")
    @classmethod
    def _code_non_empty(cls, v):
        v = (v or "").strip()
        if not v:
            raise ValueError("股票代码不能为空")
        return v

    @field_validator("action")
    @classmethod
    def _action_valid(cls, v):
        if v not in ("buy", "sell"):
            raise ValueError("action 必须是 buy 或 sell")
        return v

    @field_validator("price")
    @classmethod
    def _price_positive(cls, v):
        if v <= 0:
            raise ValueError("价格必须大于 0")
        return v

    @field_validator("shares")
    @classmethod
    def _shares_positive(cls, v):
        if v <= 0:
            raise ValueError("股数必须大于 0")
        return v
