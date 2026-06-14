"""HTML 报告导出（也用作 WeasyPrint PDF 的输入）。
顺序：
  1. 头部 + 概览
  2. 三套仓位分配方案（用户优先看）
  3. 每只股票的完整诊断（五维全展开 + AI 点评）
"""
from typing import Dict, Any
from engine.commentary import DISCLAIMER

# 颜色（A 股惯例：红=好，蓝=否决/差）
STATUS_COLOR = {
    "good":    "#E11D48",
    "neutral": "#71717A",
    "warn":    "#D97706",
    "fail":    "#2563EB",
    "na":      "#A1A1AA",
}
STAR_FILLED = "★"
STAR_EMPTY  = "☆"


def _stars_html(n: float, color: str = "#F59E0B") -> str:
    full = int(n)
    half = 1 if (n - full) >= 0.5 else 0
    empty = 5 - full - half
    s = STAR_FILLED * full
    if half:
        s += "½"
    s += STAR_EMPTY * empty
    return f'<span style="color:{color};font-size:15px;letter-spacing:.04em">{s}</span>'


def _dim_label(k: str) -> str:
    return {
        "fundamental": "基本面",
        "capital_flow": "资金面",
        "technical": "技术面",
        "risk": "风险面",
        "liquidity": "流动性",
    }.get(k, k)


def render_html(data: Dict[str, Any]) -> str:
    stocks = data.get("stocks", [])
    allocation = data.get("allocation", {}) or {}
    schemes = allocation.get("schemes", {}) or {}

    parts = ["""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<title>A股诊断报告</title>
<style>
@page { size: A4; margin: 14mm 12mm; }
* { box-sizing: border-box; }
body {
  font-family: 'PingFang SC', 'Helvetica Neue', Arial, sans-serif;
  background: #FAFAF7;
  color: #18181B;
  margin: 0;
  padding: 24px;
  line-height: 1.55;
  font-size: 13px;
}
.container { max-width: 1100px; margin: 0 auto; }

h1 {
  font-size: 28px;
  font-weight: 700;
  letter-spacing: -.03em;
  margin-bottom: 6px;
  background: linear-gradient(135deg, #EA580C 0%, #F97316 50%, #FF8FA3 100%);
  -webkit-background-clip: text;
  -webkit-text-fill-color: transparent;
  background-clip: text;
}
.meta {
  color: #71717A;
  font-size: 12.5px;
  margin-bottom: 18px;
  line-height: 1.6;
}
.meta strong { color: #18181B; font-weight: 600; }
.disclaimer {
  background: rgba(217, 119, 6, .10);
  border: 1px solid rgba(217, 119, 6, .22);
  border-radius: 8px;
  padding: 10px 14px;
  font-size: 12px;
  color: #92400E;
  margin-bottom: 24px;
}

/* 大区块标题 */
.section-h {
  font-size: 19px;
  font-weight: 700;
  letter-spacing: -.025em;
  margin: 30px 0 14px;
  display: flex;
  align-items: baseline;
  gap: 12px;
  page-break-after: avoid;
}
.section-h small {
  font-size: 11.5px;
  font-weight: 400;
  color: #71717A;
  letter-spacing: 0;
  font-family: 'SF Mono', monospace;
}

/* ── 仓位概览（小汇总）─────────────── */
.alloc-overview {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 12px;
  margin-bottom: 24px;
}
.alloc-pill {
  background: #fff;
  border: 1px solid rgba(0, 0, 0, .08);
  border-radius: 10px;
  padding: 14px 16px;
}
.alloc-pill .pill-label {
  font-size: 10.5px;
  font-weight: 600;
  color: #71717A;
  letter-spacing: .12em;
  text-transform: uppercase;
  margin-bottom: 6px;
}
.alloc-pill .pill-name {
  font-size: 15px;
  font-weight: 700;
  color: #EA580C;
  margin-bottom: 4px;
}
.alloc-pill .pill-stat {
  font-family: 'SF Mono', monospace;
  font-size: 12.5px;
  color: #3F3F46;
}

/* 三套分配 */
.scheme {
  background: #fff;
  border: 1px solid rgba(0, 0, 0, .08);
  border-radius: 12px;
  padding: 20px 22px;
  margin-bottom: 18px;
  page-break-inside: avoid;
}
.scheme-title {
  font-size: 16px;
  font-weight: 700;
  margin-bottom: 4px;
  color: #18181B;
  letter-spacing: -.015em;
}
.scheme-desc {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 14px;
  background: #FAFAF7;
  border: 1px solid rgba(0,0,0,.05);
  border-radius: 8px;
  padding: 10px 14px;
  margin: 8px 0 14px;
  font-size: 12px;
  color: #3F3F46;
}
.scheme-desc strong {
  font-size: 10px;
  display: block;
  text-transform: uppercase;
  letter-spacing: .12em;
  color: #71717A;
  font-weight: 600;
  margin-bottom: 3px;
}

/* 表格通用 */
table { width: 100%; border-collapse: collapse; font-size: 12px; }
th {
  background: #F4F2EE;
  padding: 8px 12px;
  text-align: left;
  font-weight: 600;
  font-size: 10.5px;
  text-transform: uppercase;
  letter-spacing: .08em;
  color: #71717A;
  border-bottom: 1px solid rgba(0, 0, 0, .08);
}
td {
  padding: 8px 12px;
  border-bottom: 1px solid rgba(0, 0, 0, .04);
  vertical-align: top;
}
tr:last-child td { border-bottom: none; }
tr.summary-row td {
  background: rgba(234, 88, 12, .08);
  font-weight: 600;
  color: #18181B;
}
.weight-pill {
  display: inline-block;
  background: rgba(234, 88, 12, .10);
  color: #EA580C;
  border: 1px solid rgba(234, 88, 12, .25);
  border-radius: 4px;
  padding: 2px 8px;
  font-family: 'SF Mono', monospace;
  font-weight: 600;
  font-size: 11px;
}
.vetoed-note { color: #2563EB; font-size: 11px; }

/* ── 股票卡 ─────────────────────────── */
.stock-card {
  background: #fff;
  border: 1px solid rgba(0, 0, 0, .08);
  border-radius: 14px;
  padding: 22px 26px;
  margin-bottom: 22px;
  page-break-inside: avoid;
}
.card-header {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 18px;
  margin-bottom: 14px;
  padding-bottom: 14px;
  border-bottom: 1px solid rgba(0, 0, 0, .06);
}
.card-title {
  font-size: 20px;
  font-weight: 700;
  letter-spacing: -.025em;
  color: #18181B;
  margin-bottom: 4px;
}
.stock-code-mini {
  display: inline-block;
  background: #F4F2EE;
  border: 1px solid rgba(0,0,0,.08);
  border-radius: 4px;
  padding: 2px 7px;
  font-family: 'SF Mono', monospace;
  font-size: 10.5px;
  font-weight: 500;
  color: #71717A;
  margin-left: 8px;
  letter-spacing: .04em;
  vertical-align: 2px;
}
.veto-badge, .warn-badge, .pass-badge {
  display: inline-block;
  border-radius: 999px;
  padding: 3px 10px;
  font-size: 10px;
  font-weight: 700;
  letter-spacing: .06em;
  text-transform: uppercase;
  margin-left: 8px;
  vertical-align: 2px;
}
.veto-badge { background: rgba(37, 99, 235, .10);  color: #2563EB; border: 1px solid rgba(37, 99, 235, .22); }
.warn-badge { background: rgba(217, 119, 6, .10);  color: #D97706; border: 1px solid rgba(217, 119, 6, .22); }
.pass-badge { background: rgba(225, 29, 72, .10);  color: #E11D48; border: 1px solid rgba(225, 29, 72, .22); }
.price-line { font-size: 12px; color: #71717A; margin-top: 2px; }
.price-line strong { color: #18181B; font-family: 'SF Mono', monospace; font-weight: 600; }
.composite-box { text-align: right; min-width: 130px; }
.composite-num {
  font-family: 'SF Mono', monospace;
  font-size: 36px;
  font-weight: 700;
  letter-spacing: -.04em;
  line-height: 1;
  background: linear-gradient(135deg, #EA580C 0%, #F97316 50%, #FF8FA3 100%);
  -webkit-background-clip: text;
  -webkit-text-fill-color: transparent;
  background-clip: text;
}
.composite-label {
  font-size: 9.5px;
  font-weight: 600;
  color: #71717A;
  letter-spacing: .12em;
  text-transform: uppercase;
  margin-top: 4px;
}

/* 维度块 */
.dim-block {
  margin-top: 14px;
  border: 1px solid rgba(0, 0, 0, .05);
  border-radius: 10px;
  overflow: hidden;
  page-break-inside: avoid;
}
.dim-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 10px 14px;
  background: #FAFAF7;
  border-bottom: 1px solid rgba(0, 0, 0, .05);
}
.dim-head .dim-label {
  font-size: 13px;
  font-weight: 700;
  color: #18181B;
}
.dim-head .dim-right {
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 11.5px;
  color: #3F3F46;
}
.detail-table { font-size: 11.5px; }
.detail-table th {
  background: #fff;
  font-size: 9.5px;
  padding: 6px 12px;
}
.detail-table td { padding: 7px 12px; }
.pts-good { color: #E11D48; font-weight: 600; }
.pts-warn { color: #D97706; font-weight: 600; }
.pts-fail { color: #2563EB; font-weight: 600; }
.pts-na   { color: #A1A1AA; }
.dot {
  display: inline-block;
  width: 6px; height: 6px;
  border-radius: 50%;
  margin-right: 6px;
  vertical-align: middle;
}
.err-line {
  color: #2563EB;
  background: rgba(37, 99, 235, .08);
  border-radius: 4px;
  padding: 4px 10px;
  font-size: 11px;
  margin: 4px 12px 8px;
}

/* AI 点评 */
.commentary {
  margin-top: 16px;
  background: linear-gradient(135deg, rgba(199, 168, 245, .12), rgba(166, 200, 255, .12), rgba(245, 194, 229, .12));
  border: 1px solid rgba(234, 88, 12, .18);
  border-left: 2px solid #EA580C;
  border-radius: 8px;
  padding: 14px 18px;
  page-break-inside: avoid;
}
.commentary-h {
  font-size: 10.5px;
  font-weight: 700;
  letter-spacing: .14em;
  text-transform: uppercase;
  color: #EA580C;
  margin-bottom: 8px;
}
.commentary-text {
  font-size: 12.5px;
  line-height: 1.85;
  color: #18181B;
}
.commentary-empty {
  color: #A1A1AA;
  font-style: italic;
  font-size: 12px;
}

.footer-disc {
  margin-top: 36px;
  text-align: center;
  font-size: 10.5px;
  color: #A1A1AA;
  padding-top: 18px;
  border-top: 1px dashed rgba(0,0,0,.10);
}

/* 大盘信号 banner */
.market-banner {
  margin: 20px 0;
  padding: 18px 22px;
  background: linear-gradient(135deg, #FFFBF5 0%, #FFF6EC 100%);
  border: 1px solid rgba(234,88,12,.32);
  border-radius: 14px;
}
.market-h { font-size: 12px; font-weight: 700; color: #EA580C; letter-spacing: .1em; margin-bottom: 12px; }
.market-grid { display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 14px; margin-bottom: 10px; }
.market-cell {
  padding: 10px 14px;
  background: rgba(255,255,255,.65);
  border-radius: 8px;
}
.m-label { font-size: 11px; color: #71717A; letter-spacing: .08em; text-transform: uppercase; }
.m-value { font-family: 'Geist Mono', ui-monospace, monospace; font-size: 22px; font-weight: 800; color: #18181B; margin: 4px 0 2px; }
.m-sub { font-size: 11.5px; color: #71717A; }
.market-verdict { padding-top: 10px; border-top: 1px dashed rgba(234,88,12,.32); font-size: 13px; color: #3F3F46; }

/* 三档说明 */
.depth-hint {
  margin: 12px 0 16px;
  padding: 10px 14px;
  font-size: 12.5px;
  color: #3F3F46;
  background: rgba(245,158,11,.06);
  border-left: 3px solid #F59E0B;
  border-radius: 4px;
}

/* 三档并列表格 */
.alloc-table-depth th, .alloc-table-depth td { vertical-align: top; }
.alloc-table-depth th { background: rgba(0,0,0,.025); text-align: center; }
.alloc-table-depth th.depth-mid-col, .alloc-table-depth td.depth-mid-col {
  background: rgba(234,88,12,.04);
}
.dc-row {
  display: flex; justify-content: space-between; gap: 6px;
  font-size: 11.5px; padding: 1px 0;
}
.dc-row > span:first-child { color: #A1A1AA; font-size: 10.5px; }
.dc-num { font-weight: 600; color: #18181B; font-family: 'Geist Mono', monospace; }

/* 计算方法 */
.alloc-formula {
  margin-top: 10px;
  padding: 12px 14px;
  font-size: 11.5px; line-height: 1.7;
  color: #3F3F46;
  background: rgba(0,0,0,.025);
  border-left: 2px solid #EA580C;
  border-radius: 4px;
}

/* 证据等级徽章 */
.ev-badge {
  display: inline-block;
  margin-right: 5px;
  padding: 1px 5px;
  font-size: 9px;
  font-weight: 700;
  border-radius: 3px;
  vertical-align: middle;
}
.ev-strong { background: rgba(225,29,72,.12); color: #E11D48; border: 1px solid rgba(225,29,72,.25); }
.ev-medium { background: rgba(0,0,0,.05); color: #71717A; border: 1px solid rgba(0,0,0,.08); }
.ev-weak { background: rgba(217,119,6,.08); color: #D97706; border: 1px solid rgba(217,119,6,.25); }

/* 产业链徽章 */
.industry-badge {
  display: inline-block;
  margin-left: 8px;
  padding: 2px 9px;
  font-size: 11px;
  font-weight: 600;
  border-radius: 999px;
}

/* 仓位信号 panel */
.signal-panel, .catalysts-panel {
  margin-top: 12px;
  padding: 12px 16px;
  background: rgba(234,88,12,.04);
  border-left: 2px solid #EA580C;
  border-radius: 6px;
}
.catalysts-panel { background: rgba(0,0,0,.02); border-left-color: #71717A; }
.signal-h { display: flex; justify-content: space-between; align-items: baseline; margin-bottom: 8px; }
.s-label { font-size: 11px; font-weight: 700; color: #71717A; letter-spacing: .12em; text-transform: uppercase; }
.signal-list { list-style: none; padding: 0; margin: 0; display: flex; flex-wrap: wrap; gap: 8px 18px; font-size: 12.5px; color: #3F3F46; }

/* 催化剂 pill */
.cat-pill {
  display: inline-block;
  margin-right: 6px;
  padding: 3px 9px;
  font-size: 11px;
  font-weight: 600;
  border-radius: 999px;
}
</style>
</head>
<body>
<div class="container">"""]

    # ─── 头部 ─────────────────────────────
    cap = data.get('total_capital')
    cap_html = f"总资金 <strong>{cap:,.0f}</strong> 元　·" if cap else ""
    parts.append(f"""
<h1>A 股诊断报告</h1>
<div class="meta">
  生成时间 <strong>{data.get('generated_at')}</strong>　·
  数据截至 <strong>{data.get('data_date')}</strong>　·
  {cap_html}
  共 <strong>{data.get('stock_count')}</strong> 只
  （通过 <strong>{data.get('passed_count')}</strong> / 否决 <strong>{data.get('vetoed_count')}</strong>）
  <br>本报告为时点快照，仅反映当前公开数据，数据存在延迟。
</div>
<div class="disclaimer">⚠ {DISCLAIMER}</div>
""")

    # ─── 大盘信号 banner（仅 allocation 模式） ─────
    market = allocation.get("market") if allocation else None
    if market:
        coef_pct = int((market.get("coef") or 0) * 100)
        verdict = market.get("verdict", "")
        parts.append(f"""
<div class="market-banner">
  <div class="market-h">🌡 今日市场判断 · {market.get('data_date', '')}</div>
  <div class="market-grid">
    <div class="market-cell"><div class="m-label">沪深300 PE</div><div class="m-value">{market.get('pe_current', '—') if market.get('pe_current') is not None else '—'}</div><div class="m-sub">历史分位 {market.get('pe_pct', '—')}%</div></div>
    <div class="market-cell"><div class="m-label">上证 RSI(14)</div><div class="m-value">{market.get('rsi', '—') if market.get('rsi') is not None else '—'}</div><div class="m-sub">{'超卖+10%' if (market.get('rsi_adj') or 0) > 0 else '超买-10%' if (market.get('rsi_adj') or 0) < 0 else '中性'}</div></div>
    <div class="market-cell"><div class="m-label">建议总仓系数</div><div class="m-value" style="color:#EA580C">{coef_pct}%</div><div class="m-sub">即 {100-coef_pct}% 留作机动现金</div></div>
  </div>
  <div class="market-verdict">📊 {verdict}</div>
</div>
""")

    # ─── 仓位分配三档并列 ─────
    if schemes:
        parts.append('<div class="section-h">仓位分配方案 <small>三档并列 · 已综合大盘+个股+研究深度信号</small></div>')
        parts.append('<div class="depth-hint">💡 <strong>三档为单股仓位上限</strong>：浅 = 听说过；中 = 看过财报；深 = 自己拆过产业链。按你对每只股的把握程度对照金额下单，剩余即机动现金。</div>')

        for key in ["equal", "risk_weighted", "score_weighted"]:
            scheme = schemes.get(key)
            if not scheme:
                continue
            by_depth = scheme.get("by_depth") or {}
            base_list = (by_depth.get("medium", {}).get("buy_list") or scheme.get("buy_list") or [])
            # 按 code 索引每档
            idx = {d: {r.get("code"): r for r in (by_depth.get(d, {}).get("buy_list") or [])}
                   for d in ("shallow", "medium", "deep")}

            def cell(r):
                if not r or (not r.get("shares") and not r.get("target_amount")):
                    return "—"
                tgt = f"¥{(r.get('target_amount') or 0):,.0f}"
                sh = r.get("shares") or 0
                sh_str = f"{sh:,} 股" if sh > 0 else "-"
                tc = r.get("total_cost") or 0
                cost = f"¥{tc:,.0f}" if tc > 0 else "-"
                return f"<div class='dc-row'><span>目标</span><span class='dc-num'>{tgt}</span></div><div class='dc-row'><span>股数</span><span>{sh_str}</span></div><div class='dc-row'><span>花费</span><span>{cost}</span></div>"

            def sum_cell(d):
                s = (by_depth.get(d) or {}).get("summary") or {}
                inv = s.get("total_invested") or 0
                fees = s.get("total_fees") or 0
                rem = s.get("remaining_cash") or 0
                return f"<div class='dc-row'><span>投入</span><span class='dc-num'>¥{inv:,.0f}</span></div><div class='dc-row'><span>费用</span><span>¥{fees:,.0f}</span></div><div class='dc-row'><span>剩余</span><span>¥{rem:,.0f}</span></div>"

            parts.append(f"""<div class="scheme">
<div class="scheme-title">{scheme.get('name', '')}</div>
<div class="scheme-desc">
  <div><strong>策略逻辑</strong>{scheme.get('description', '')}</div>
  <div><strong>适用场景</strong>{scheme.get('applicable', '')}</div>
</div>
<table class="alloc-table-depth">
  <thead><tr><th>股票</th><th>浅(≤10%)</th><th class="depth-mid-col">中(≤20%)</th><th>深(≤30%)</th><th>备注</th></tr></thead>
  <tbody>""")
            for r in base_list:
                code = r.get("code", "")
                note = r.get("note") or ""
                note_class = "vetoed-note" if "否决" in note or "失败" in note else ""
                parts.append(
                    f"<tr><td><strong>{r.get('name','')}</strong><br>"
                    f"<span style='color:#71717A;font-family:monospace;font-size:10.5px'>{code}</span></td>"
                    f"<td>{cell(idx['shallow'].get(code))}</td>"
                    f"<td class='depth-mid-col'>{cell(idx['medium'].get(code))}</td>"
                    f"<td>{cell(idx['deep'].get(code))}</td>"
                    f"<td class='{note_class}'>{note}</td></tr>"
                )
            parts.append(
                f"<tr class='summary-row'><td><strong>汇总</strong></td>"
                f"<td>{sum_cell('shallow')}</td>"
                f"<td class='depth-mid-col'>{sum_cell('medium')}</td>"
                f"<td>{sum_cell('deep')}</td><td></td></tr>"
            )
            # 计算方法
            if market:
                pe_pct = market.get("pe_pct", "—")
                coef_p = int((market.get("coef") or 0) * 100)
                formula = (
                    f"<div class='alloc-formula'>"
                    f"<strong>📐 计算方法</strong><br>"
                    f"① 基础权重（{scheme.get('name')} 方案分配）<br>"
                    f"② × 个股信号乘子（综合评分 + 资金流 + 催化剂 + 上行空间）<br>"
                    f"③ × 大盘系数 {coef_p}%（沪深 300 PE 分位 {pe_pct}%）→ 总仓位上限<br>"
                    f"④ 单股 ≤ 深度档 cap，超出转为机动现金"
                    f"</div>"
                )
            else:
                formula = ""
            parts.append(f"</tbody></table>{formula}</div>")

    # ─── 个股诊断详情 ───
    parts.append('<div class="section-h">个股诊断详情 <small>五维评分 / 明细溯源 / AI 点评</small></div>')

    EV_BADGE = {
        "strong": '<span class="ev-badge ev-strong">硬</span>',
        "medium": '<span class="ev-badge ev-medium">中</span>',
        "weak":   '<span class="ev-badge ev-weak">弱</span>',
    }
    CHAIN_CLR = {"upstream": "#E11D48", "midstream": "#EA580C", "downstream": "#2563EB"}
    CHAIN_LB = {"upstream": "上游", "midstream": "中游", "downstream": "下游"}
    CAT_LABEL = {
        "earnings": "财报", "shareholding": "增减持", "operations": "经营",
        "personnel": "高管", "dividend": "分红", "warning": "风险", "other": "其他",
    }
    CAT_CLR = {
        "earnings": "#E11D48", "shareholding": "#EA580C", "operations": "#4f46e5",
        "personnel": "#3F3F46", "dividend": "#E11D48", "warning": "#2563EB", "other": "#A1A1AA",
    }

    for s in stocks:
        vetoed = s.get("vetoed")
        low_warn = s.get("low_score_warning")
        if vetoed:
            badge = '<span class="veto-badge">已否决</span>'
        elif low_warn:
            badge = '<span class="warn-badge">建议下调</span>'
        else:
            badge = '<span class="pass-badge">通过</span>'

        price_str = f"{s['price']:.2f}" if s.get("price") else "N/A"
        circ_str = f"流通市值 {s['circ_cap']/1e8:.0f} 亿" if s.get("circ_cap") else ""

        # 产业链 + 行业徽章
        ind = s.get("industry") or {}
        ind_html = ""
        if ind.get("chain_position") and ind["chain_position"] != "unknown":
            color = CHAIN_CLR.get(ind["chain_position"], "#71717A")
            label = CHAIN_LB.get(ind["chain_position"], ind["chain_position"])
            ind_short = (ind.get("industry") or "").split("-")[-1]
            ind_html = f"<span class='industry-badge' style='background:{color}1A;color:{color}'>⛓ {label}{' · '+ind_short if ind_short else ''}</span>"

        # 研报覆盖度 + 上行空间
        rating = s.get("rating") or {}
        consensus = rating.get("consensus") or {}
        total_cov = consensus.get("bullish", 0) + consensus.get("neutral", 0) + consensus.get("bearish", 0)
        rating_html = ""
        target_avg = rating.get("target_avg")
        if target_avg and s.get("price"):
            upside = (target_avg - s["price"]) / s["price"] * 100
            up_color = "#E11D48" if upside >= 0 else "#2563EB"
            sign = "+" if upside >= 0 else ""
            rating_html = (f" · 研报覆盖 <strong>{total_cov}</strong> 家"
                          f" · 一致目标价 <strong>¥{target_avg:.2f}</strong>"
                          f" · <span style='color:{up_color};font-weight:600'>上行空间 {sign}{upside:.1f}%</span>")
        elif total_cov > 0:
            rating_html = f" · 研报覆盖 <strong>{total_cov}</strong> 家"

        parts.append(f"""<div class="stock-card">
<div class="card-header">
  <div style="flex:1">
    <div class="card-title">{s.get('name', '')}
      <span class="stock-code-mini">{s.get('code', '')}</span>
      {badge}{ind_html}
    </div>
    <div class="price-line">现价 <strong>¥{price_str}</strong>{' · ' + circ_str if circ_str else ''}{' · 日期 ' + s.get('price_date', '') if s.get('price_date') else ''}{rating_html}</div>
  </div>
  <div class="composite-box">
    <div>{_stars_html(s.get('composite_stars', 0))}</div>
    <div class="composite-num">{s.get('composite_stars', 0):.1f}</div>
    <div class="composite-label">综合星级</div>
  </div>
</div>""")

        if vetoed and s.get("veto_reason"):
            parts.append(f'<div style="background:rgba(37,99,235,.08);border:1px solid rgba(37,99,235,.22);border-radius:6px;padding:8px 12px;font-size:12px;color:#2563EB;margin-bottom:8px"><strong>否决原因：</strong>{s["veto_reason"]}</div>')

        # 五维全展开（含证据徽章）
        for k, dim in (s.get("dimensions", {}) or {}).items():
            stars = dim.get("stars", 0)
            veto = dim.get("veto", False)
            parts.append(f"""<div class="dim-block">
<div class="dim-head">
  <span class="dim-label">{_dim_label(k)}</span>
  <span class="dim-right">{_stars_html(stars)} <span style='font-family:monospace;font-weight:600'>{stars:.1f}</span>{' · <span style="color:#2563EB;font-weight:600">已否决</span>' if veto else ''}</span>
</div>
<table class="detail-table">
  <tr><th>指标</th><th>数值</th><th>评分标准</th><th>得分</th><th>状态</th><th>数据日期</th></tr>""")
            for d in dim.get("details", []):
                color = STATUS_COLOR.get(d.get("status", "na"), "#A1A1AA")
                pts_str = f"{d.get('points', 0):+.2f}" if d.get("points") else "±0.00"
                status_label = {"good":"优","warn":"警","fail":"差","neutral":"中","na":"缺"}.get(d.get("status",""), d.get("status",""))
                ev_badge = EV_BADGE.get(d.get("evidence", "medium"), EV_BADGE["medium"])
                parts.append(
                    f"<tr><td>{ev_badge}{d['metric']}</td><td>{d.get('value', '')}</td>"
                    f"<td style='color:#71717A'>{d.get('threshold', '')}</td>"
                    f"<td style='color:{color};font-weight:600'>{pts_str}</td>"
                    f"<td><span class='dot' style='background:{color}'></span>{status_label}</td>"
                    f"<td style='color:#A1A1AA;font-size:10.5px'>{d.get('date') or '-'}</td></tr>"
                )
            parts.append("</table>")
            for err in (dim.get("errors") or []):
                parts.append(f"<div class='err-line'>数据错误：{err}</div>")
            parts.append("</div>")

        # AI 点评
        commentary = s.get("commentary")
        commentary_err = s.get("commentary_error")
        parts.append('<div class="commentary"><div class="commentary-h">● AI 点评</div>')
        if commentary:
            comm_html = commentary.replace("\n\n", "<br><br>").replace("\n", "<br>")
            parts.append(f'<div class="commentary-text">{comm_html}</div>')
        elif commentary_err:
            parts.append(f'<div class="commentary-empty">点评生成失败：{commentary_err}</div>')
        else:
            parts.append('<div class="commentary-empty">点评未生成（请在网页等待生成完成后再导出）</div>')
        parts.append(f'<div style="font-size:10px;color:#A1A1AA;margin-top:10px;padding-top:10px;border-top:1px dashed rgba(0,0,0,.10)">{DISCLAIMER}</div>')
        parts.append('</div>')

        # 仓位信号 panel
        sig = s.get("signal") or {}
        if sig.get("reasons"):
            mult = sig.get("multiplier") or 1.0
            mult_color = "#E11D48" if mult >= 1.15 else "#2563EB" if mult <= 0.85 else "#71717A"
            mult_label = "加成" if mult > 1 else "减成" if mult < 1 else "中性"
            mult_text = f"×{mult:.2f}（仓位{mult_label}）" if mult > 0 else "0%（不持有）"
            reasons_html = "".join(f"<li>{r}</li>" for r in sig["reasons"])
            parts.append(f"""<div class="signal-panel">
  <div class="signal-h"><span class="s-label">仓位信号 · POSITION SIGNAL</span>
    <span style="color:{mult_color};font-weight:700;font-family:monospace">{mult_text}</span>
  </div>
  <ul class="signal-list">{reasons_html}</ul>
</div>""")

        # 催化剂事件
        cat = s.get("catalysts") or {}
        cat_items = cat.get("items") or []
        cat_counts = cat.get("counts") or {}
        if cat_items:
            priority = ["warning", "earnings", "operations", "shareholding", "dividend", "personnel", "other"]
            pills = []
            for c in priority:
                if cat_counts.get(c):
                    label = CAT_LABEL[c]; color = CAT_CLR[c]
                    pills.append(f"<span class='cat-pill' style='background:{color}1A;color:{color}'>{label} {cat_counts[c]}</span>")
            sorted_items = sorted(cat_items, key=lambda it: priority.index(it.get("category", "other")))
            rows = "".join(
                f"<tr><td style='color:#71717A;font-family:monospace'>{it.get('date','')}</td>"
                f"<td><span class='cat-pill' style='background:{CAT_CLR[it.get('category','other')]}1A;color:{CAT_CLR[it.get('category','other')]};padding:2px 6px;font-size:10px'>{CAT_LABEL[it.get('category','other')]}</span></td>"
                f"<td>{it.get('title','')}</td></tr>"
                for it in sorted_items[:10]
            )
            parts.append(f"""<div class="catalysts-panel">
  <div class="signal-h"><span class="s-label">近 30 天催化剂 · {len(cat_items)} 条</span></div>
  <div style="margin:8px 0">{''.join(pills)}</div>
  <table class="detail-table"><tr><th style="width:90px">日期</th><th style="width:60px">类别</th><th>标题</th></tr>{rows}</table>
</div>""")

        # 诊股专属深度上下文
        deep_ctx = s.get("_deep_context")
        if deep_ctx:
            # 机构评级 items
            rating_items = (deep_ctx.get("rating") or {}).get("items") or []
            if rating_items:
                rate_rows = "".join(
                    f"<tr><td style='font-family:monospace;color:#71717A'>{it.get('date','')}</td>"
                    f"<td><strong>{it.get('institute','')}</strong></td>"
                    f"<td>{it.get('rating','')}</td>"
                    f"<td>{it.get('target') if it.get('target') and str(it['target']).lower() != 'nan' else '—'}</td></tr>"
                    for it in rating_items[:10]
                )
                parts.append(f'<div class="catalysts-panel"><div class="signal-h"><span class="s-label">机构评级 · 近 {len(rating_items)} 条</span></div>'
                             f'<table class="detail-table"><tr><th>日期</th><th>机构</th><th>评级</th><th>目标价</th></tr>{rate_rows}</table></div>')
            # 财报趋势
            trend = (deep_ctx.get("earnings_trend") or {}).get("trend") or []
            if trend:
                tr_rows = "".join(
                    f"<tr><td><strong>{q.get('period','')}</strong></td>"
                    f"<td>{q.get('revenue','')}</td>"
                    f"<td>{q.get('revenue_yoy','')}</td>"
                    f"<td>{q.get('profit','')}</td>"
                    f"<td>{q.get('profit_yoy','')}</td>"
                    f"<td>{q.get('roe','')}</td></tr>"
                    for q in trend
                )
                parts.append(f'<div class="catalysts-panel"><div class="signal-h"><span class="s-label">近 5 期财报趋势</span></div>'
                             f'<table class="detail-table"><tr><th>报告期</th><th>营收</th><th>营收同比</th><th>净利</th><th>净利同比</th><th>ROE</th></tr>{tr_rows}</table></div>')
            # 新闻
            news_items = (deep_ctx.get("news") or {}).get("items") or []
            if news_items:
                def _news_li(n):
                    title = n.get("title", "")
                    time_s = n.get("time", "")
                    src = n.get("source", "")
                    brief = n.get("brief", "")
                    src_html = f" · {src}" if src else ""
                    brief_html = (f'<div style="font-size:12px;color:#3F3F46;margin-top:4px">{brief}</div>'
                                   if brief else "")
                    return (f"<li><div style='font-weight:600;color:#18181B;margin-bottom:2px'>{title}</div>"
                            f"<div style='font-size:11px;color:#71717A'>{time_s}{src_html}</div>"
                            f"{brief_html}</li>")
                news_html = "".join(_news_li(n) for n in news_items[:5])
                parts.append(f'<div class="catalysts-panel"><div class="signal-h"><span class="s-label">近期新闻 · {len(news_items)} 条</span></div>'
                             f'<ul style="list-style:none;padding:0;margin:8px 0 0">{news_html}</ul></div>')

        parts.append("</div>")  # close stock-card

    parts.append(f'<div class="footer-disc">{DISCLAIMER}</div>')
    parts.append("</div></body></html>")
    return "\n".join(parts)
