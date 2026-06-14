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
    # Serenity 方法论新增字段（两种模式都返回）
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
