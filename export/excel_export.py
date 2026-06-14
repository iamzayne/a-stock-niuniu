"""Excel 报告导出（openpyxl）— 包含所有新字段。

Sheet 结构：
  1. 综合诊断 — 一只股一行（含五维星级、综合、信号乘子、产业链、行业 PE 偏离、商誉、点评摘要）
  2. 大盘信号 — PE / RSI / 系数 / 解读（仅 allocation 模式）
  3. 三档仓位 — 三套方案 × 浅/中/深档 并列
  4. 评分明细 — 一指标一行（含证据等级 / 日期）
  5. 催化剂事件 — 一事件一行（按股 / 日期 / 类别）
  6. 机构评级 — 一条评级一行
  7. 仓位信号原因 — 一原因一行
"""
import tempfile
from typing import Dict, Any

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter
from engine.commentary import DISCLAIMER

# ── 颜色 / 边框 ──────────────────────────────
_THIN = Side(border_style="thin", color="D1D5DB")
_BORDER = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)

_FILL_HEADER  = PatternFill("solid", fgColor="1E40AF")   # 深蓝
_FILL_LIGHT   = PatternFill("solid", fgColor="F1F5F9")
_FILL_GOOD    = PatternFill("solid", fgColor="FEE2E2")   # 红=好（A股惯例）
_FILL_WARN    = PatternFill("solid", fgColor="FEF3C7")   # 黄=警
_FILL_FAIL    = PatternFill("solid", fgColor="DBEAFE")   # 蓝=差（A股惯例）
_FILL_NEUTRAL = PatternFill("solid", fgColor="F1F5F9")
_FILL_SUMMARY = PatternFill("solid", fgColor="FFEDD5")   # 浅橙
_FILL_MARKET  = PatternFill("solid", fgColor="FFFBF5")
_FILL_MID_COL = PatternFill("solid", fgColor="FEF7EF")   # 中档列底色

# A 股惯例：红=好/优（pts > 0），蓝=差/否决（pts < 0）
STATUS_FILL = {
    "good": _FILL_GOOD, "neutral": _FILL_NEUTRAL, "warn": _FILL_WARN,
    "fail": _FILL_FAIL, "na": None,
}
EV_LABEL = {"strong": "硬", "medium": "中", "weak": "弱"}
CHAIN_LB = {"upstream": "上游", "midstream": "中游", "downstream": "下游", "unknown": "—"}
CAT_LABEL = {
    "earnings": "财报", "shareholding": "增减持", "operations": "经营",
    "personnel": "高管", "dividend": "分红", "warning": "风险", "other": "其他",
}


# ── 通用工具 ────────────────────────────────
def _hdr(ws, row, col, text, fill=None):
    cell = ws.cell(row=row, column=col, value=text)
    cell.font = Font(bold=True, color="FFFFFF", size=10)
    cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    cell.border = _BORDER
    cell.fill = fill or _FILL_HEADER
    return cell


def _cell(ws, row, col, value, fill=None, bold=False, number_format=None,
           color=None, halign="left"):
    cell = ws.cell(row=row, column=col, value=value)
    font_kwargs = {"bold": bold, "size": 10}
    if color:
        font_kwargs["color"] = color
    cell.font = Font(**font_kwargs)
    cell.border = _BORDER
    cell.alignment = Alignment(horizontal=halign, vertical="center", wrap_text=True)
    if fill:
        cell.fill = fill
    if number_format:
        cell.number_format = number_format
    return cell


def _set_widths(ws, widths):
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w


# ── 入口 ────────────────────────────────────
def render_excel(data: Dict[str, Any]) -> str:
    wb = Workbook()
    wb.remove(wb.active)

    _sheet_summary(wb, data)
    if data.get("allocation"):
        _sheet_market(wb, data)
        _sheet_allocation(wb, data)
    _sheet_details(wb, data)
    _sheet_catalysts(wb, data)
    _sheet_ratings(wb, data)
    _sheet_signals(wb, data)

    path = tempfile.mktemp(suffix=".xlsx")
    wb.save(path)
    return path


# ─────────────────────────────────────────────
# Sheet 1: 综合诊断
# ─────────────────────────────────────────────
def _sheet_summary(wb, data):
    ws = wb.create_sheet(title="综合诊断")

    # 标题
    ws.merge_cells("A1:M1")
    cap = data.get("total_capital")
    cap_str = f"  总资金：{cap:,.0f}元" if cap else ""
    t = ws["A1"]
    t.value = f"A 股诊断报告  生成 {data.get('generated_at')}  数据截至 {data.get('data_date')}{cap_str}"
    t.font = Font(bold=True, size=13, color="1E3A8A")
    t.alignment = Alignment(horizontal="left", vertical="center")
    ws.row_dimensions[1].height = 24

    ws.merge_cells("A2:M2")
    ws["A2"].value = f"⚠ {DISCLAIMER}"
    ws["A2"].font = Font(size=9, color="92400E", italic=True)
    ws["A2"].fill = PatternFill("solid", fgColor="FEF3C7")
    ws["A2"].alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
    ws.row_dimensions[2].height = 30

    headers = [
        "代码", "名称", "状态", "产业链", "现价", "综合星级",
        "基本面", "资金面", "技术面", "风险面", "流动性",
        "信号乘子", "AI 点评摘要",
    ]
    for i, h in enumerate(headers, 1):
        _hdr(ws, 4, i, h)

    for ri, s in enumerate(data.get("stocks", []), 5):
        # 状态
        if s.get("vetoed"):
            status, fill_s = "否决", _FILL_FAIL
        elif s.get("low_score_warning"):
            status, fill_s = "建议下调", _FILL_WARN
        else:
            status, fill_s = "通过", _FILL_GOOD
        # 产业链
        ind = s.get("industry") or {}
        chain = CHAIN_LB.get(ind.get("chain_position"), "—")
        ind_short = (ind.get("industry") or "").split("-")[-1]
        chain_text = f"{chain} · {ind_short}" if ind_short else chain
        # 信号乘子
        sig = s.get("signal") or {}
        mult = sig.get("multiplier")
        mult_str = f"×{mult:.2f}" if mult else "—"
        mult_fill = (_FILL_GOOD if mult and mult >= 1.15
                     else _FILL_FAIL if mult and mult <= 0.85
                     else _FILL_NEUTRAL if mult else None)

        _cell(ws, ri, 1, s.get("code"))
        _cell(ws, ri, 2, s.get("name"), bold=True)
        _cell(ws, ri, 3, status, fill=fill_s, halign="center")
        _cell(ws, ri, 4, chain_text)
        _cell(ws, ri, 5, s.get("price"), number_format="#,##0.00", halign="right")
        stars = s.get("composite_stars", 0)
        _cell(ws, ri, 6, f"{stars:.1f}★", halign="center",
              bold=True, color="EA580C")

        dim_keys = ["fundamental", "capital_flow", "technical", "risk", "liquidity"]
        for ci, k in enumerate(dim_keys, 7):
            dim = (s.get("dimensions") or {}).get(k) or {}
            d_stars = dim.get("stars", 0)
            d_veto = dim.get("veto", False)
            val = "否决" if d_veto else f"{d_stars:.1f}"
            fill = _FILL_FAIL if d_veto else (_FILL_WARN if d_stars < 3 else _FILL_GOOD)
            _cell(ws, ri, ci, val, fill=fill, halign="center")

        _cell(ws, ri, 12, mult_str, fill=mult_fill, halign="center")
        commentary = (s.get("commentary") or "")[:120]
        _cell(ws, ri, 13, commentary)
        ws.row_dimensions[ri].height = 36

    _set_widths(ws, [9, 12, 9, 26, 10, 10, 8, 8, 8, 8, 8, 9, 60])


# ─────────────────────────────────────────────
# Sheet 2: 大盘信号
# ─────────────────────────────────────────────
def _sheet_market(wb, data):
    market = (data.get("allocation") or {}).get("market") or {}
    if not market:
        return
    ws = wb.create_sheet(title="大盘信号")

    ws.merge_cells("A1:C1")
    t = ws["A1"]
    t.value = f"🌡 今日市场判断 · {market.get('data_date', '')}"
    t.font = Font(bold=True, size=13, color="EA580C")
    t.alignment = Alignment(horizontal="left", vertical="center")
    ws.row_dimensions[1].height = 24

    rows = [
        ("指标", "数值", "说明"),
        ("沪深 300 PE-TTM",
         market.get("pe_current"),
         f"历史分位 {market.get('pe_pct', '—')}%"),
        ("上证 RSI(14)",
         market.get("rsi"),
         f"修正 {market.get('rsi_adj', 0):+.2f}"),
        ("PE 分位基础系数",
         f"{(market.get('base_coef') or 0) * 100:.0f}%",
         "PE 分位区间决定的基础仓位"),
        ("RSI 修正",
         f"{market.get('rsi_adj', 0):+.2f}",
         "超卖+10% / 超买-10%"),
        ("建议总仓系数",
         f"{(market.get('coef') or 0) * 100:.0f}%",
         f"即 {100-int((market.get('coef') or 0)*100)}% 留作机动现金"),
    ]
    for ri, r in enumerate(rows, 3):
        for ci, v in enumerate(r, 1):
            if ri == 3:
                _hdr(ws, ri, ci, v)
            else:
                fill = _FILL_MARKET if ri > 3 else None
                _cell(ws, ri, ci, v, fill=fill, bold=(ci == 1))
        ws.row_dimensions[ri].height = 22

    # verdict
    ws.merge_cells(f"A{3+len(rows)}:C{3+len(rows)}")
    v_cell = ws.cell(row=3+len(rows), column=1)
    v_cell.value = f"📊 {market.get('verdict', '')}"
    v_cell.font = Font(bold=True, size=11, color="3F3F46")
    v_cell.fill = _FILL_SUMMARY
    v_cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
    v_cell.border = _BORDER
    ws.row_dimensions[3+len(rows)].height = 28

    _set_widths(ws, [22, 16, 50])


# ─────────────────────────────────────────────
# Sheet 3: 三档仓位（三套方案 × 三档并列）
# ─────────────────────────────────────────────
def _sheet_allocation(wb, data):
    schemes = (data.get("allocation") or {}).get("schemes") or {}
    if not schemes:
        return
    ws = wb.create_sheet(title="三档仓位")

    # 顶部说明
    ws.merge_cells("A1:N1")
    h = ws["A1"]
    h.value = "💡 三档为单股仓位上限：浅(≤10%) = 听说过；中(≤20%) = 看过财报；深(≤30%) = 自己拆过产业链。剩余即机动现金。"
    h.font = Font(size=10, color="3F3F46", italic=True)
    h.fill = PatternFill("solid", fgColor="FEF3C7")
    h.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
    ws.row_dimensions[1].height = 32

    cur_row = 3
    for key in ["equal", "risk_weighted", "score_weighted"]:
        scheme = schemes.get(key)
        if not scheme:
            continue
        by_depth = scheme.get("by_depth") or {}
        base_list = (by_depth.get("medium", {}).get("buy_list")
                     or scheme.get("buy_list") or [])

        # 方案标题
        ws.merge_cells(f"A{cur_row}:N{cur_row}")
        t = ws.cell(row=cur_row, column=1)
        t.value = f"{scheme.get('name', key)}  ·  {scheme.get('description', '')}"
        t.font = Font(bold=True, size=12, color="1E3A8A")
        t.alignment = Alignment(horizontal="left", vertical="center")
        ws.row_dimensions[cur_row].height = 22
        cur_row += 1

        # 表头：股票 / 代码 / 浅(3列：目标/股数/花费) / 中(3) / 深(3) / 备注 / 合计依据
        ws.merge_cells(f"C{cur_row}:E{cur_row}")
        ws.merge_cells(f"F{cur_row}:H{cur_row}")
        ws.merge_cells(f"I{cur_row}:K{cur_row}")
        _hdr(ws, cur_row, 1, "名称")
        _hdr(ws, cur_row, 2, "代码")
        _hdr(ws, cur_row, 3, "浅档 (≤10%)")
        _hdr(ws, cur_row, 6, "中档 (≤20%)")
        ws.cell(row=cur_row, column=6).fill = PatternFill("solid", fgColor="C2410C")  # 中档标突
        _hdr(ws, cur_row, 9, "深档 (≤30%)")
        _hdr(ws, cur_row, 12, "备注")
        _hdr(ws, cur_row, 13, "权重中")
        cur_row += 1

        # 子表头
        for ci, label in enumerate(["目标", "股数", "花费"], 3):
            _hdr(ws, cur_row, ci, label, fill=PatternFill("solid", fgColor="3F3F46"))
        for ci, label in enumerate(["目标", "股数", "花费"], 6):
            _hdr(ws, cur_row, ci, label, fill=PatternFill("solid", fgColor="C2410C"))
        for ci, label in enumerate(["目标", "股数", "花费"], 9):
            _hdr(ws, cur_row, ci, label, fill=PatternFill("solid", fgColor="3F3F46"))
        cur_row += 1

        # 索引每档
        idx = {d: {r.get("code"): r for r in (by_depth.get(d, {}).get("buy_list") or [])}
               for d in ("shallow", "medium", "deep")}

        def fill_depth_row(rrow, code, depth, base_col):
            r = (idx.get(depth) or {}).get(code) or {}
            tgt = r.get("target_amount") or 0
            sh = r.get("shares") or 0
            cost = r.get("total_cost") or 0
            mid_fill = _FILL_MID_COL if depth == "medium" else None
            _cell(ws, rrow, base_col,     tgt, number_format="#,##0", halign="right", fill=mid_fill)
            _cell(ws, rrow, base_col + 1, sh,  number_format="#,##0", halign="right", fill=mid_fill)
            _cell(ws, rrow, base_col + 2, cost, number_format="#,##0", halign="right", fill=mid_fill)

        for r in base_list:
            code = r.get("code", "")
            _cell(ws, cur_row, 1, r.get("name"), bold=True)
            _cell(ws, cur_row, 2, code)
            fill_depth_row(cur_row, code, "shallow", 3)
            fill_depth_row(cur_row, code, "medium",  6)
            fill_depth_row(cur_row, code, "deep",    9)
            _cell(ws, cur_row, 12, r.get("note") or "")
            _cell(ws, cur_row, 13, f"{(r.get('weight') or 0) * 100:.2f}%", halign="right")
            cur_row += 1

        # 汇总行
        _cell(ws, cur_row, 1, "汇总", bold=True, fill=_FILL_SUMMARY)
        _cell(ws, cur_row, 2, "", fill=_FILL_SUMMARY)
        for ci, depth in enumerate(("shallow", "medium", "deep")):
            base_col = 3 + ci * 3
            s = (by_depth.get(depth) or {}).get("summary") or {}
            f = _FILL_SUMMARY if depth != "medium" else _FILL_MID_COL
            _cell(ws, cur_row, base_col, s.get("total_invested", 0), number_format="#,##0", halign="right", fill=f, bold=True)
            _cell(ws, cur_row, base_col + 1, "投入", halign="center", fill=f)
            _cell(ws, cur_row, base_col + 2, s.get("remaining_cash", 0), number_format="#,##0", halign="right", fill=f, bold=True)
        _cell(ws, cur_row, 12, "目标 / 股数 / 投入", fill=_FILL_SUMMARY)
        _cell(ws, cur_row, 13, "", fill=_FILL_SUMMARY)
        cur_row += 2   # 方案之间留白

    _set_widths(ws, [10, 9, 11, 9, 11, 11, 9, 11, 11, 9, 11, 18, 9])


# ─────────────────────────────────────────────
# Sheet 4: 评分明细（含证据等级）
# ─────────────────────────────────────────────
def _sheet_details(wb, data):
    ws = wb.create_sheet(title="评分明细")
    dim_labels = {"fundamental": "基本面", "capital_flow": "资金面",
                  "technical": "技术面", "risk": "风险面", "liquidity": "流动性"}

    headers = ["股票", "代码", "维度", "证据", "指标", "数值", "判断标准", "得分调整", "状态", "数据日期"]
    for i, h in enumerate(headers, 1):
        _hdr(ws, 1, i, h)

    row = 2
    for s in data.get("stocks", []):
        for dk, dim in (s.get("dimensions") or {}).items():
            for detail in (dim.get("details") or []):
                fill = STATUS_FILL.get(detail.get("status"), None)
                ev = detail.get("evidence", "medium")
                ev_label = EV_LABEL.get(ev, "中")
                ev_fill = (_FILL_GOOD if ev == "strong"
                           else _FILL_WARN if ev == "weak"
                           else _FILL_NEUTRAL)
                _cell(ws, row, 1, s.get("name"))
                _cell(ws, row, 2, s.get("code"))
                _cell(ws, row, 3, dim_labels.get(dk, dk))
                _cell(ws, row, 4, ev_label, fill=ev_fill, halign="center", bold=True)
                _cell(ws, row, 5, detail.get("metric"))
                _cell(ws, row, 6, str(detail.get("value", "")))
                _cell(ws, row, 7, detail.get("threshold", ""))
                pts = detail.get("points", 0) or 0
                _cell(ws, row, 8, pts, number_format="+0.00;-0.00;0.00", halign="right")
                _cell(ws, row, 9, detail.get("status", ""), fill=fill, halign="center")
                _cell(ws, row, 10, detail.get("date") or "—")
                row += 1

    _set_widths(ws, [12, 9, 8, 6, 22, 18, 30, 10, 8, 12])


# ─────────────────────────────────────────────
# Sheet 5: 催化剂事件
# ─────────────────────────────────────────────
def _sheet_catalysts(wb, data):
    ws = wb.create_sheet(title="催化剂事件")
    headers = ["股票", "代码", "日期", "类别", "事件标题", "原始类型"]
    for i, h in enumerate(headers, 1):
        _hdr(ws, 1, i, h)
    row = 2
    for s in data.get("stocks", []):
        cat = s.get("catalysts") or {}
        for it in (cat.get("items") or []):
            category = it.get("category", "other")
            cat_label = CAT_LABEL.get(category, category)
            fill = (_FILL_FAIL if category == "warning"
                    else _FILL_GOOD if category in ("earnings", "dividend", "operations")
                    else _FILL_NEUTRAL)
            _cell(ws, row, 1, s.get("name"))
            _cell(ws, row, 2, s.get("code"))
            _cell(ws, row, 3, it.get("date"))
            _cell(ws, row, 4, cat_label, fill=fill, halign="center", bold=True)
            _cell(ws, row, 5, it.get("title"))
            _cell(ws, row, 6, it.get("type", ""))
            row += 1
    _set_widths(ws, [12, 9, 12, 9, 60, 22])


# ─────────────────────────────────────────────
# Sheet 6: 机构评级（含一致目标价）
# ─────────────────────────────────────────────
def _sheet_ratings(wb, data):
    ws = wb.create_sheet(title="机构评级")
    headers = ["股票", "代码", "覆盖家数", "一致目标价", "目标最高", "目标最低",
               "现价", "上行空间(%)", "看多", "中性", "减持"]
    for i, h in enumerate(headers, 1):
        _hdr(ws, 1, i, h)
    row = 2
    for s in data.get("stocks", []):
        rating = s.get("rating") or {}
        c = rating.get("consensus") or {}
        total = c.get("bullish", 0) + c.get("neutral", 0) + c.get("bearish", 0)
        if total == 0 and not rating.get("target_avg"):
            continue
        target_avg = rating.get("target_avg")
        price = s.get("price")
        upside = ((target_avg - price) / price * 100) if (target_avg and price) else None
        _cell(ws, row, 1, s.get("name"))
        _cell(ws, row, 2, s.get("code"))
        _cell(ws, row, 3, total, halign="center")
        _cell(ws, row, 4, target_avg, number_format="#,##0.00", halign="right")
        _cell(ws, row, 5, rating.get("target_max"), number_format="#,##0.00", halign="right")
        _cell(ws, row, 6, rating.get("target_min"), number_format="#,##0.00", halign="right")
        _cell(ws, row, 7, price, number_format="#,##0.00", halign="right")
        if upside is not None:
            fill = _FILL_GOOD if upside >= 0 else _FILL_FAIL
            _cell(ws, row, 8, upside, number_format="+0.0;-0.0;0.0",
                  fill=fill, halign="right", bold=True)
        else:
            _cell(ws, row, 8, "—", halign="center")
        _cell(ws, row, 9, c.get("bullish", 0), fill=_FILL_GOOD, halign="center")
        _cell(ws, row, 10, c.get("neutral", 0), halign="center")
        _cell(ws, row, 11, c.get("bearish", 0), fill=_FILL_FAIL, halign="center")
        row += 1
    _set_widths(ws, [12, 9, 9, 12, 12, 12, 10, 12, 8, 8, 8])


# ─────────────────────────────────────────────
# Sheet 7: 仓位信号原因（每股展开）
# ─────────────────────────────────────────────
def _sheet_signals(wb, data):
    ws = wb.create_sheet(title="仓位信号")
    headers = ["股票", "代码", "乘子", "原因"]
    for i, h in enumerate(headers, 1):
        _hdr(ws, 1, i, h)
    row = 2
    for s in data.get("stocks", []):
        sig = s.get("signal") or {}
        reasons = sig.get("reasons") or []
        if not reasons:
            continue
        mult = sig.get("multiplier", 1.0) or 1.0
        mult_fill = (_FILL_GOOD if mult >= 1.15 else _FILL_FAIL if mult <= 0.85 else _FILL_NEUTRAL)
        # 第一行写乘子，后面写原因
        for i, reason in enumerate(reasons):
            if i == 0:
                _cell(ws, row, 1, s.get("name"), bold=True)
                _cell(ws, row, 2, s.get("code"))
                _cell(ws, row, 3, f"×{mult:.2f}", fill=mult_fill,
                      bold=True, halign="center")
            else:
                _cell(ws, row, 1, "")
                _cell(ws, row, 2, "")
                _cell(ws, row, 3, "")
            _cell(ws, row, 4, reason)
            row += 1
    _set_widths(ws, [12, 9, 10, 50])
