"""
A 股牛牛 — 简洁报告风格 PDF 导出。
结构（用户偏好）：
  · 无封面、无目录、无执行摘要
  · 第一页直接进入「仓位分配方案」大标题
  · 之后进入「个股诊断详情」大标题，每只股票以**名称**为 H1
  · 全程页眉页脚（报告名 / 日期 / 页码 / 工具名 / 左下小色块）
"""
import os
import tempfile
import logging
from typing import Dict, Any, List

from engine.commentary import DISCLAIMER

logger = logging.getLogger(__name__)


def render_pdf(data: Dict[str, Any]) -> str:
    try:
        return _render_weasyprint(data)
    except Exception as e:
        logger.info("weasyprint 不可用，使用 reportlab: %s", str(e)[:80])
        return _render_reportlab(data)


def _render_weasyprint(data: Dict[str, Any]) -> str:
    from weasyprint import HTML as WP_HTML
    from export.html_export import render_html
    html_str = render_html(data)
    path = tempfile.mktemp(suffix=".pdf")
    WP_HTML(string=html_str, base_url=".").write_pdf(path)
    return path


def _register_fonts():
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    candidates = [
        ("/System/Library/Fonts/PingFang.ttc", 0, 2),
        ("/System/Library/Fonts/STHeiti Light.ttc", 0, 0),
    ]
    for fpath, idx_r, idx_b in candidates:
        if not os.path.exists(fpath):
            continue
        try:
            pdfmetrics.registerFont(TTFont("CN", fpath, subfontIndex=idx_r))
            try:
                pdfmetrics.registerFont(TTFont("CN-B", fpath, subfontIndex=idx_b))
                return "CN", "CN-B"
            except Exception:
                return "CN", "CN"
        except Exception:
            continue
    return "Helvetica", "Helvetica-Bold"


# ═════════════════════════════════════════════
# Reportlab 实现
# ═════════════════════════════════════════════
def _render_reportlab(data: Dict[str, Any]) -> str:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.lib import colors
    from reportlab.platypus import (
        BaseDocTemplate, PageTemplate, Frame,
        Paragraph, Spacer, Table, TableStyle,
        PageBreak, KeepTogether, HRFlowable,
    )

    font_n, font_b = _register_fonts()

    # ─── 调色（橙红主题）───
    C_INK    = colors.HexColor("#0F1419")
    C_TEXT   = colors.HexColor("#1F2937")
    C_TEXT2  = colors.HexColor("#374151")
    C_MUTED  = colors.HexColor("#6B7280")
    C_FAINT  = colors.HexColor("#9CA3AF")
    C_BORDER = colors.HexColor("#E5E2DC")
    C_RULE   = colors.HexColor("#D1D5DB")
    C_BG     = colors.HexColor("#FAFAF7")
    C_BG_2   = colors.HexColor("#F4F2EE")

    C_ACCENT = colors.HexColor("#EA580C")       # 橙红主色
    C_ACCENT2= colors.HexColor("#F97316")       # 亮橙
    C_ACC_BG = colors.HexColor("#FEF2EB")
    C_ACC_LN = colors.HexColor("#FED7AA")

    C_UP   = colors.HexColor("#E11D48")    # 红 = 优（A股惯例）
    C_DOWN = colors.HexColor("#2563EB")    # 蓝 = 差/否决
    C_WARN = colors.HexColor("#D97706")
    C_STAR = colors.HexColor("#F59E0B")

    STATUS_COLOR = {"good": C_UP, "warn": C_WARN, "fail": C_DOWN,
                    "neutral": C_MUTED, "na": C_FAINT}
    STATUS_LABEL = {"good": "优", "warn": "警", "fail": "差",
                    "neutral": "中", "na": "缺"}

    # ─── 页面尺寸 ───
    PAGE_W, PAGE_H = A4
    M_L = M_R = 20 * mm
    M_T = 24 * mm
    M_B = 22 * mm
    CONTENT_W = PAGE_W - M_L - M_R

    # ─── 报告元数据 ───
    GEN_TS   = data.get("generated_at", "")
    DATA_DT  = data.get("data_date", "")
    CAPITAL  = data.get("total_capital", 0) or 0
    N_STOCK  = data.get("stock_count", 0)
    N_PASS   = data.get("passed_count", 0)
    N_VETO   = data.get("vetoed_count", 0)

    # ════════════════════════════════════════
    # 页眉页脚（每页都有）
    # ════════════════════════════════════════
    def draw_chrome(canvas, doc):
        canvas.saveState()
        # ── 页眉：左为报告名，右为日期；下方一条细线
        canvas.setFillColor(C_INK)
        canvas.setFont(font_b, 9)
        canvas.drawString(M_L, PAGE_H - 13 * mm, "A 股 · 牛牛诊断报告")
        canvas.setFillColor(C_MUTED)
        canvas.setFont(font_n, 8.5)
        canvas.drawRightString(PAGE_W - M_R, PAGE_H - 13 * mm,
                               f"数据 {DATA_DT}  ·  生成 {GEN_TS}")
        canvas.setStrokeColor(C_BORDER)
        canvas.setLineWidth(0.4)
        canvas.line(M_L, PAGE_H - 15.5 * mm,
                    PAGE_W - M_R, PAGE_H - 15.5 * mm)

        # ── 页脚：左为工具名，右为页码；上方细线
        canvas.line(M_L, 14.5 * mm, PAGE_W - M_R, 14.5 * mm)
        canvas.setFillColor(C_MUTED)
        canvas.setFont(font_n, 8)
        meta = "A股牛牛  ·  本地量化诊断工具"
        if CAPITAL:
            meta += f"  ·  总资金 ¥{CAPITAL:,.0f}  ·  共 {N_STOCK} 只（通过 {N_PASS} / 否决 {N_VETO}）"
        else:
            meta += f"  ·  诊股模式 · 标的 {N_STOCK} 只"
        canvas.drawString(M_L, 9 * mm, meta)
        canvas.setFont(font_b, 9)
        canvas.setFillColor(C_INK)
        canvas.drawRightString(PAGE_W - M_R, 9 * mm, f"— {doc.page:02d} —")

        # 左下短色块
        canvas.setFillColor(C_ACCENT)
        canvas.rect(0, M_B - 4.5 * mm, 6 * mm, 1.2 * mm, fill=1, stroke=0)
        canvas.restoreState()

    # 单一内容模板（无封面）
    content_frame = Frame(M_L, M_B, CONTENT_W, PAGE_H - M_T - M_B,
                          leftPadding=0, rightPadding=0,
                          topPadding=0, bottomPadding=0, id="content")
    content_tpl = PageTemplate(id="content", frames=[content_frame], onPage=draw_chrome)

    path = tempfile.mktemp(suffix=".pdf")
    doc = BaseDocTemplate(
        path, pagesize=A4,
        leftMargin=M_L, rightMargin=M_R,
        topMargin=M_T, bottomMargin=M_B,
        title="A 股牛牛 诊断报告",
        author="A股牛牛",
    )
    doc.addPageTemplates([content_tpl])

    # ─── 文字样式 ───
    s_meta = ParagraphStyle("meta", fontName=font_n, fontSize=9, leading=13,
                            textColor=C_MUTED)
    s_disclaimer = ParagraphStyle("disc", fontName=font_n, fontSize=8.5, leading=12,
                                  textColor=C_WARN, backColor=C_ACC_BG,
                                  borderColor=C_ACC_LN, borderWidth=0.5,
                                  borderPadding=8)

    # 章节大标题：仅一条 thick rule + 大标题 + 小英文副标
    s_chapter_kicker = ParagraphStyle("ck", fontName=font_b, fontSize=10, leading=13,
                                       textColor=C_ACCENT, spaceBefore=0, spaceAfter=4,
                                       letterSpacing=2)
    s_chapter_title = ParagraphStyle("ct", fontName=font_b, fontSize=32, leading=36,
                                      textColor=C_INK, spaceBefore=0, spaceAfter=6)
    s_chapter_sub   = ParagraphStyle("cs", fontName=font_n, fontSize=11, leading=15,
                                      textColor=C_MUTED, spaceBefore=0, spaceAfter=16)

    # 股票名 H1
    s_stock_h1 = ParagraphStyle("sh1", fontName=font_b, fontSize=28, leading=34,
                                textColor=C_INK, spaceBefore=0, spaceAfter=2)
    s_stock_meta = ParagraphStyle("sm", fontName=font_n, fontSize=10, leading=14,
                                  textColor=C_MUTED)

    s_h3 = ParagraphStyle("h3", fontName=font_b, fontSize=13, leading=18,
                          textColor=C_INK, spaceBefore=12, spaceAfter=4)
    s_h3_kicker = ParagraphStyle("h3k", fontName=font_b, fontSize=9, leading=12,
                                  textColor=C_ACCENT, spaceBefore=10, spaceAfter=0)

    s_body = ParagraphStyle("b", fontName=font_n, fontSize=10, leading=15,
                            textColor=C_TEXT)
    s_body2 = ParagraphStyle("b2", fontName=font_n, fontSize=9, leading=13,
                             textColor=C_TEXT2)
    s_small = ParagraphStyle("sm", fontName=font_n, fontSize=8, leading=11,
                             textColor=C_MUTED)

    s_dim_label = ParagraphStyle("dl", fontName=font_b, fontSize=11.5, leading=15,
                                 textColor=C_INK)
    s_right = ParagraphStyle("r", fontName=font_n, fontSize=10, leading=14,
                             textColor=C_TEXT, alignment=2)

    s_comm_h = ParagraphStyle("ch", fontName=font_b, fontSize=9, leading=12,
                              textColor=C_ACCENT, alignment=0)
    s_comm = ParagraphStyle("c", fontName=font_n, fontSize=10, leading=17,
                            textColor=C_INK)

    s_disc_end = ParagraphStyle("de", fontName=font_n, fontSize=8, leading=12,
                                 textColor=C_FAINT, alignment=1)

    # ════════════════════════════════════════
    # 工具：星 + 大标题块
    # ════════════════════════════════════════
    def stars(n: float) -> str:
        full = int(n)
        half = 1 if (n - full) >= 0.5 else 0
        empty = 5 - full - half
        return "★" * full + ("½" if half else "") + "☆" * empty

    def escape_xml(s) -> str:
        """转义 Paragraph 标记里的 < > &，避免破坏 XML 解析。"""
        if s is None:
            return ""
        return (str(s)
                .replace("&", "&amp;")
                .replace("<", "&lt;")
                .replace(">", "&gt;"))

    def big_section_title(kicker: str, title_cn: str, title_en: str) -> List:
        """大区段标题：粗细线 + 小英文 + 大中文 + 小英文副标"""
        out = []
        out.append(HRFlowable(width=CONTENT_W, thickness=3.0, color=C_ACCENT,
                              spaceBefore=8, spaceAfter=10))
        out.append(Paragraph(kicker, s_chapter_kicker))
        out.append(Paragraph(title_cn, s_chapter_title))
        out.append(Paragraph(title_en, s_chapter_sub))
        return out

    # ════════════════════════════════════════
    # 报告内容
    # ════════════════════════════════════════
    story = []

    # 顶部报告元信息（极简）
    story.append(Paragraph(f"⚠ {DISCLAIMER}", s_disclaimer))
    story.append(Spacer(1, 6 * mm))

    # ════════════════════════════════════════
    # 仓位分配方案（仅当存在 allocation 时）
    # ════════════════════════════════════════
    allocation = data.get("allocation") or {}
    schemes = allocation.get("schemes") or {}
    market = allocation.get("market")
    if schemes:
        story.extend(big_section_title(
            "PORTFOLIO  ·  ALLOCATION",
            "仓位分配方案",
            "三套并行 · 三层信号叠加（大盘 + 个股 + 研究深度）"
        ))

        # ── 大盘信号 banner ─────────────────
        if market:
            s_market_h = ParagraphStyle("mkth", fontName=font_b, fontSize=9, leading=12,
                                         textColor=C_ACCENT)
            s_market_label = ParagraphStyle("mkll", fontName=font_n, fontSize=7.5, leading=10,
                                             textColor=C_MUTED)
            s_market_value = ParagraphStyle("mkv", fontName=font_b, fontSize=18, leading=22,
                                             textColor=C_INK, alignment=0)
            s_market_sub = ParagraphStyle("mksub", fontName=font_n, fontSize=8, leading=11,
                                           textColor=C_TEXT)
            pe_cur = market.get("pe_current")
            pe_pct = market.get("pe_pct")
            rsi    = market.get("rsi")
            coef   = market.get("coef") or 0
            coef_pct = int(coef * 100)
            verdict = market.get("verdict") or ""
            data_date = market.get("data_date") or ""

            mk_cell = lambda label, val, sub: [
                Paragraph(label, s_market_label),
                Spacer(1, 2),
                Paragraph(val, s_market_value),
                Paragraph(sub, s_market_sub),
            ]
            banner_tbl = Table([[
                Paragraph(f"🌡 今日市场判断 · {data_date}", s_market_h),
                "", "",
            ], [
                mk_cell("沪深300 PE",
                        f"{pe_cur:.2f}" if pe_cur else "—",
                        f"历史分位 {pe_pct}%" if pe_pct is not None else "—"),
                mk_cell("上证 RSI(14)",
                        f"{rsi}" if rsi is not None else "—",
                        "中性" if rsi is None or 30 <= rsi <= 70 else ("超卖+10%" if rsi < 30 else "超买-10%")),
                mk_cell("建议总仓系数",
                        f"{coef_pct}%",
                        f"即 {100-coef_pct}% 留作机动现金"),
            ], [
                Paragraph(f"📊 {escape_xml(verdict)}", s_body2),
                "", "",
            ]], colWidths=[CONTENT_W/3, CONTENT_W/3, CONTENT_W/3])
            banner_tbl.setStyle(TableStyle([
                ("SPAN", (0, 0), (-1, 0)),
                ("SPAN", (0, 2), (-1, 2)),
                ("BACKGROUND", (0, 0), (-1, -1), C_ACC_BG),
                ("BOX", (0, 0), (-1, -1), 0.6, C_ACC_LN),
                ("LEFTPADDING", (0, 0), (-1, -1), 12),
                ("RIGHTPADDING", (0, 0), (-1, -1), 12),
                ("TOPPADDING", (0, 0), (-1, -1), 10),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 10),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LINEABOVE", (0, 2), (-1, 2), 0.4, C_ACC_LN),
            ]))
            story.append(banner_tbl)
            story.append(Spacer(1, 6 * mm))

        scheme_keys = ["equal", "risk_weighted", "score_weighted"]
        # 三档相关样式
        s_a_cell  = ParagraphStyle("ac",  fontName=font_n, fontSize=8.2, leading=11,
                                    textColor=C_INK)
        s_a_note  = ParagraphStyle("an",  fontName=font_n, fontSize=7.6, leading=10,
                                    textColor=C_MUTED)
        s_depth_amt = ParagraphStyle("damt", fontName=font_b, fontSize=8.5, leading=11.5,
                                      textColor=C_INK, alignment=2)
        s_depth_sub = ParagraphStyle("dsub", fontName=font_n, fontSize=7.5, leading=10.5,
                                      textColor=C_MUTED, alignment=2)

        def render_depth_cell(r):
            if not r or (not r.get("shares") and not r.get("target_amount")):
                return Paragraph("—", s_depth_sub)
            tgt = f"¥{(r.get('target_amount') or 0):,.0f}"
            sh = r.get("shares") or 0
            sh_str = f"{sh:,} 股" if sh > 0 else "-"
            total = r.get("total_cost") or 0
            cost = f"¥{total:,.0f}" if total > 0 else "-"
            return [
                Paragraph(f"目标 {tgt}", s_depth_amt),
                Paragraph(f"股数 {sh_str}", s_depth_sub),
                Paragraph(f"花费 {cost}", s_depth_sub),
            ]

        for key in scheme_keys:
            sch = schemes.get(key)
            if not sch:
                continue

            story.append(Paragraph("ALLOCATION", s_h3_kicker))
            story.append(Paragraph(sch.get("name", ""), s_h3))

            # 策略 + 适用并排
            meta_tbl = Table([[
                [Paragraph("<b>策略逻辑</b>", s_small),
                 Spacer(1, 2),
                 Paragraph(sch.get("description", ""), s_body2)],
                [Paragraph("<b>适用场景</b>", s_small),
                 Spacer(1, 2),
                 Paragraph(sch.get("applicable", ""), s_body2)],
            ]], colWidths=[CONTENT_W / 2 - 4*mm, CONTENT_W / 2 - 4*mm])
            meta_tbl.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, -1), C_BG_2),
                ("LEFTPADDING", (0, 0), (-1, -1), 12),
                ("RIGHTPADDING", (0, 0), (-1, -1), 12),
                ("TOPPADDING", (0, 0), (-1, -1), 10),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 10),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LINEBEFORE", (0, 0), (0, 0), 2, C_ACCENT),
            ]))
            story.append(Spacer(1, 3 * mm))
            story.append(meta_tbl)
            story.append(Spacer(1, 3 * mm))

            # 三档说明
            depth_hint_p = Paragraph(
                "<b>三档为单股仓位上限</b>：浅 = 听说过；中 = 看过财报；深 = 自己拆过产业链。"
                "按你对每只股的把握程度对照金额下单，剩余即机动现金。",
                ParagraphStyle("dhint", fontName=font_n, fontSize=8.5, leading=12,
                                textColor=C_TEXT, leftIndent=8, rightIndent=8,
                                spaceBefore=4, spaceAfter=4,
                                borderColor=C_ACC_LN, borderWidth=0,
                                borderPadding=6, backColor=colors.HexColor("#FFFBF5"))
            )
            story.append(depth_hint_p)
            story.append(Spacer(1, 3 * mm))

            # 三档并列表格
            by_depth = sch.get("by_depth") or {}
            base_list = (by_depth.get("medium", {}).get("buy_list")
                         or sch.get("buy_list") or [])

            # 按 code 索引每档
            idx = {}
            for d in ("shallow", "medium", "deep"):
                bl = (by_depth.get(d) or {}).get("buy_list") or []
                idx[d] = {r.get("code"): r for r in bl}

            rows = [["股票", "浅(≤10%)", "中(≤20%)", "深(≤30%)", "备注"]]
            for r in base_list:
                code = r.get("code", "")
                note = r.get("note") or "—"
                # 股票列：名称 + 代码
                stock_cell = [
                    Paragraph(f"<b>{escape_xml(r.get('name', ''))}</b>", s_a_cell),
                    Paragraph(f"<font color='{C_MUTED.hexval()}' size='7'>{code}</font>", s_a_cell),
                ]
                rows.append([
                    stock_cell,
                    render_depth_cell(idx["shallow"].get(code)),
                    render_depth_cell(idx["medium"].get(code)),
                    render_depth_cell(idx["deep"].get(code)),
                    Paragraph(escape_xml(note), s_a_note),
                ])
            # 汇总行
            sum_cell = lambda d: (
                [
                    Paragraph(f"投入 ¥{(by_depth[d]['summary']['total_invested'] or 0):,.0f}", s_depth_amt),
                    Paragraph(f"费用 ¥{(by_depth[d]['summary']['total_fees'] or 0):,.0f}", s_depth_sub),
                    Paragraph(f"剩余 ¥{(by_depth[d]['summary']['remaining_cash'] or 0):,.0f}", s_depth_sub),
                ] if (by_depth.get(d) or {}).get("summary") else Paragraph("—", s_depth_sub)
            )
            rows.append([
                Paragraph("<b>汇总</b>", s_a_cell),
                sum_cell("shallow"),
                sum_cell("medium"),
                sum_cell("deep"),
                "",
            ])
            scheme_tbl = Table(rows, colWidths=[
                32*mm, 42*mm, 42*mm, 42*mm, 24*mm
            ])
            scheme_tbl.setStyle(TableStyle([
                ("FONTNAME", (0, 0), (-1, -1), font_n),
                ("FONTNAME", (0, 0), (-1, 0), font_b),
                ("FONTSIZE", (0, 0), (-1, 0), 8),
                ("ALIGN", (1, 0), (3, 0), "CENTER"),
                ("BACKGROUND", (1, 0), (3, 0), colors.HexColor("#FAFAF8")),
                ("BACKGROUND", (2, 1), (2, -2), colors.HexColor("#FEF7EF")),   # 中档列淡橙底
                ("LEADING", (0, 0), (-1, -1), 12),
                ("TEXTCOLOR", (0, 0), (-1, 0), C_MUTED),
                ("LINEABOVE", (0, 0), (-1, 0), 1.0, C_INK),
                ("LINEBELOW", (0, 0), (-1, 0), 0.5, C_INK),
                ("LINEBELOW", (0, 1), (-1, -2), 0.25, C_BORDER),
                ("LINEABOVE", (0, -1), (-1, -1), 0.6, C_ACCENT),
                ("FONTNAME", (0, -1), (-1, -1), font_b),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 5),
                ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ]))
            story.append(scheme_tbl)
            story.append(Spacer(1, 3 * mm))

            # 表下方计算方法说明
            coef_pct = int((market.get("coef") or 0) * 100) if market else None
            pe_pct = market.get("pe_pct") if market else None
            verdict = market.get("verdict") if market else ""
            formula_lines = [
                "<b>📐 计算方法</b>",
                "① 基础权重（按方案规则分配）",
                "② × 个股信号乘子（综合评分 + 资金流 + 催化剂 + 上行空间）",
                f"③ × 大盘系数 {coef_pct}%（沪深 300 PE 分位 {pe_pct}%）→ 总仓位上限"
                    if coef_pct is not None else "③ × 大盘系数（沪深 300 PE 分位）→ 总仓位上限",
                "④ 单股不超过深度档 cap（浅 10% / 中 20% / 深 30%），超出转为机动现金",
            ]
            if verdict:
                formula_lines.append(f"<b>💡 当前判断：</b>{escape_xml(verdict)}")
            formula_p = Paragraph(
                "<br/>".join(formula_lines),
                ParagraphStyle("ffml", fontName=font_n, fontSize=8.2, leading=12,
                                textColor=C_TEXT, leftIndent=8, rightIndent=8,
                                spaceBefore=4, spaceAfter=4,
                                borderPadding=6, backColor=colors.HexColor("#F7F6F2"))
            )
            story.append(formula_p)
            story.append(Spacer(1, 6 * mm))

    # ════════════════════════════════════════
    # 个股诊断详情
    # ════════════════════════════════════════
    # 只有当上面渲染了仓位分配方案（多股 portfolio 模式）才翻页；
    # 诊股模式没有 schemes 时，紧接在风险提示下方写，避免第一页空白
    if schemes:
        story.append(PageBreak())
    else:
        story.append(Spacer(1, 2 * mm))
    story.extend(big_section_title(
        "STOCK  ·  DIAGNOSIS",
        "个股诊断详情",
        "每只股票包含五维评分 / 明细溯源 / AI 点评"
    ))

    dim_labels = {
        "fundamental": "基本面",
        "capital_flow": "资金面",
        "technical":    "技术面",
        "risk":         "风险面",
        "liquidity":    "流动性",
    }

    for stk_idx, stk in enumerate(data.get("stocks", []), start=1):
        vetoed = stk.get("vetoed")
        low_warn = stk.get("low_score_warning")
        if vetoed:
            badge_text = "已否决"; badge_color = C_DOWN
        elif low_warn:
            badge_text = "建议下调"; badge_color = C_WARN
        else:
            badge_text = "通过"; badge_color = C_UP

        price_str = f"¥{stk['price']:.2f}" if stk.get("price") else "—"
        circ_str = f"流通市值 {stk['circ_cap']/1e8:.0f} 亿" if stk.get("circ_cap") else ""
        date_str = stk.get("price_date") or ""
        stars_n = stk.get("composite_stars", 0)
        name = stk.get("name") or stk.get("code", "")

        # ── 名称作为 H1（大标题）+ 右侧综合星级 ──
        # 研报覆盖度 + 上行空间（Serenity 方法论的证据强度维度）
        rating = stk.get("rating") or {}
        target_avg = rating.get("target_avg")
        price_val = stk.get("price")
        consensus = rating.get("consensus") or {}
        total_cov = (consensus.get("bullish", 0) + consensus.get("neutral", 0) + consensus.get("bearish", 0))
        rating_html = ""
        if target_avg and price_val:
            upside = (target_avg - price_val) / price_val * 100
            up_color = C_UP if upside >= 0 else C_DOWN
            sign = "+" if upside >= 0 else ""
            rating_html = (
                f"&nbsp;·&nbsp;研报覆盖 <b>{total_cov}</b> 家"
                f"&nbsp;·&nbsp;一致目标价 <b>¥{target_avg:.2f}</b>"
                f"&nbsp;·&nbsp;<font color='{up_color.hexval()}'><b>上行空间 {sign}{upside:.1f}%</b></font>"
            )
        elif total_cov > 0:
            rating_html = f"&nbsp;·&nbsp;研报覆盖 <b>{total_cov}</b> 家（无目标价）"

        # 产业链位置徽章
        ind = stk.get("industry") or {}
        ind_html = ""
        if ind.get("chain_position") and ind["chain_position"] != "unknown":
            chain_color_map = {
                "upstream":   C_UP,      # 红 (上游)
                "midstream":  C_ACCENT,  # 橙 (中游)
                "downstream": C_DOWN,    # 蓝 (下游)
            }
            chain_label_map = {"upstream": "上游", "midstream": "中游", "downstream": "下游"}
            ccolor = chain_color_map.get(ind["chain_position"], C_FAINT)
            clabel = chain_label_map.get(ind["chain_position"], ind.get("chain_label", ""))
            ind_short = (ind.get("industry") or "").split("-")[-1]
            ind_html = (
                f"&nbsp;<font color='{ccolor.hexval()}' size='10'><b>⛓ {clabel}"
                f"{' · ' + ind_short if ind_short else ''}</b></font>"
            )
        elif ind.get("industry"):
            ind_html = f"&nbsp;<font color='{C_FAINT.hexval()}' size='10'>⛓ {ind['industry'].split('-')[-1]}</font>"

        left_block = [
            Paragraph(
                f"{name}"
                f"&nbsp;<font color='{C_MUTED.hexval()}' size='12'>{stk.get('code','')}</font>"
                f"&nbsp;<font color='{badge_color.hexval()}' size='10'><b>●&nbsp;{badge_text}</b></font>"
                + ind_html,
                s_stock_h1
            ),
            Spacer(1, 2),
            Paragraph(
                f"现价 <b>{price_str}</b>"
                + (f"&nbsp;·&nbsp;{circ_str}" if circ_str else "")
                + (f"&nbsp;·&nbsp;数据 {date_str}" if date_str else "")
                + rating_html,
                s_stock_meta
            ),
        ]
        # 星级 / 大数字 / 标签三个独立段，各自独立行高，避免互相覆盖
        s_right_stars = ParagraphStyle(
            "rs", parent=s_right, fontSize=16, leading=22, textColor=C_STAR
        )
        s_right_num = ParagraphStyle(
            "rn", parent=s_right, fontSize=30, leading=36, textColor=C_ACCENT
        )
        s_right_label = ParagraphStyle(
            "rl", parent=s_small, alignment=2, textColor=C_MUTED, leading=12
        )
        right_block = [
            Paragraph(stars(stars_n), s_right_stars),
            Spacer(1, 4),
            Paragraph(
                f"<b>{stars_n:.1f}</b>"
                f"<font color='{C_MUTED.hexval()}' size='10'>  / 5.0</font>",
                s_right_num
            ),
            Spacer(1, 2),
            Paragraph("综合星级", s_right_label),
        ]
        hdr_tbl = Table([[left_block, right_block]],
                        colWidths=[CONTENT_W * 0.62, CONTENT_W * 0.38])
        hdr_tbl.setStyle(TableStyle([
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LINEABOVE", (0, 0), (-1, 0), 1.2, C_INK),
            ("LINEBELOW", (0, 0), (-1, 0), 0.5, C_BORDER),
            ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ("TOPPADDING", (0, 0), (-1, -1), 12),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 14),
        ]))
        story.append(hdr_tbl)
        story.append(Spacer(1, 4 * mm))

        if vetoed and stk.get("veto_reason"):
            story.append(KeepTogether([
                Paragraph(
                    f"<font color='{C_DOWN.hexval()}'><b>否决原因  </b>{stk['veto_reason']}</font>",
                    s_body
                ),
                Spacer(1, 4 * mm),
            ]))

        # ── 五维明细表 ──
        for k, label in dim_labels.items():
            dim = (stk.get("dimensions") or {}).get(k)
            if not dim:
                continue
            ds = dim.get("stars", 0)
            d_veto = dim.get("veto", False)
            details = dim.get("details") or []
            errors = dim.get("errors") or []

            dim_head = Table([[
                Paragraph(label, s_dim_label),
                Paragraph(
                    f"<font color='{C_STAR.hexval()}' size='10'>{stars(ds)}</font>"
                    f" &nbsp;<b><font color='{C_INK.hexval()}'>{ds:.1f}</font></b>"
                    + (f" &nbsp;<font color='{C_DOWN.hexval()}' size='8'><b>已否决</b></font>" if d_veto else ""),
                    s_right
                ),
            ]], colWidths=[CONTENT_W * 0.4, CONTENT_W * 0.6])
            dim_head.setStyle(TableStyle([
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LINEBELOW", (0, 0), (-1, 0), 0.6, C_INK),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]))

            # 单元格用 Paragraph 包装，长文本自动折行（不再截断）
            s_cell      = ParagraphStyle("dc",  fontName=font_n, fontSize=8.3, leading=11,
                                          textColor=C_INK)
            s_cell_mut  = ParagraphStyle("dcm", fontName=font_n, fontSize=8.3, leading=11,
                                          textColor=C_TEXT)
            s_cell_thr  = ParagraphStyle("dct", fontName=font_n, fontSize=7.8, leading=10.5,
                                          textColor=C_MUTED)
            s_cell_date = ParagraphStyle("dcd", fontName=font_n, fontSize=7.8, leading=10.5,
                                          textColor=C_FAINT, alignment=0)

            # 证据等级徽章配色
            _EV_BADGE = {
                "strong": ("硬", C_UP,    colors.HexColor("#FDE8EC")),
                "medium": ("中", C_MUTED, colors.HexColor("#F0F0EE")),
                "weak":   ("弱", C_WARN,  colors.HexColor("#FFF1DE")),
            }

            det_rows = [["指标", "数值", "评分标准", "得分", "状态", "日期"]]
            for d in details:
                status = d.get("status", "na")
                pts = d.get("points", 0) or 0
                pts_str = f"{pts:+.2f}" if pts else "±0.00"
                clr = STATUS_COLOR.get(status, C_FAINT)
                s_cell_pts = ParagraphStyle(
                    f"pts_{status}", parent=s_cell, fontName=font_b, textColor=clr, alignment=0
                )
                s_cell_st = ParagraphStyle(
                    f"st_{status}", parent=s_cell, fontName=font_b, textColor=clr, alignment=0
                )
                # 指标名前加证据徽章
                ev_label, ev_color, _bg = _EV_BADGE.get(d.get("evidence", "medium"), _EV_BADGE["medium"])
                metric_html = (
                    f"<font color='{ev_color.hexval()}' size='6'><b>[{ev_label}]</b></font> "
                    + escape_xml(d.get("metric", ""))
                )
                det_rows.append([
                    Paragraph(metric_html,                        s_cell),
                    Paragraph(escape_xml(d.get("value", "")),     s_cell_mut),
                    Paragraph(escape_xml(d.get("threshold", "")), s_cell_thr),
                    Paragraph(pts_str,                            s_cell_pts),
                    Paragraph(STATUS_LABEL.get(status, status),   s_cell_st),
                    Paragraph(str(d.get("date") or "—")[:10],     s_cell_date),
                ])
            det_tbl = Table(det_rows, colWidths=[
                26*mm, 38*mm, 50*mm, 16*mm, 14*mm, 24*mm
            ])
            tbl_style = [
                ("FONTNAME", (0, 0), (-1, 0), font_b),
                ("FONTSIZE", (0, 0), (-1, 0), 7.2),
                ("LEADING", (0, 0), (-1, 0), 12),
                ("TEXTCOLOR", (0, 0), (-1, 0), C_MUTED),
                ("LINEBELOW", (0, 0), (-1, 0), 0.4, C_RULE),
                ("LINEBELOW", (0, 1), (-1, -1), 0.2, C_BORDER),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]
            det_tbl.setStyle(TableStyle(tbl_style))

            dim_pieces = [dim_head, Spacer(1, 1), det_tbl]
            for err in errors:
                dim_pieces.append(Paragraph(
                    f"<font color='{C_DOWN.hexval()}' size='7.5'>● 数据错误：{err}</font>",
                    s_small
                ))
            dim_pieces.append(Spacer(1, 4 * mm))
            story.append(KeepTogether(dim_pieces))

        # ── AI 点评 ──
        commentary = stk.get("commentary")
        commentary_err = stk.get("commentary_error")
        if commentary or commentary_err:
            inner_rows = [
                [Paragraph("AI · 点评 / Commentary", s_comm_h)],
            ]
            if commentary:
                # 把段落分隔（\n\n / \n）转成 <br/>，保留三段式结构
                comm_html = escape_xml(commentary).replace("\n\n", "<br/><br/>").replace("\n", "<br/>")
                inner_rows.append([Paragraph(comm_html, s_comm)])
            else:
                inner_rows.append([Paragraph(
                    f"点评生成失败：{escape_xml(commentary_err)}", s_small
                )])
            inner_rows.append([Paragraph(
                f"<font color='{C_FAINT.hexval()}' size='7'>{DISCLAIMER}</font>",
                s_small
            )])
            comm_tbl = Table(inner_rows, colWidths=[CONTENT_W])
            comm_tbl.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, -1), C_ACC_BG),
                ("LINEBEFORE", (0, 0), (0, -1), 2, C_ACCENT),
                ("BOX", (0, 0), (-1, -1), 0.4, C_ACC_LN),
                ("LEFTPADDING", (0, 0), (-1, -1), 14),
                ("RIGHTPADDING", (0, 0), (-1, -1), 14),
                ("TOPPADDING", (0, 0), (0, 0), 10),
                ("BOTTOMPADDING", (0, 0), (0, 0), 4),
                ("TOPPADDING", (0, 1), (0, 1), 0),
                ("BOTTOMPADDING", (0, 1), (0, 1), 8),
                ("TOPPADDING", (0, 2), (0, 2), 4),
                ("BOTTOMPADDING", (0, -1), (-1, -1), 10),
            ]))
            story.append(Spacer(1, 4 * mm))
            story.append(comm_tbl)

        # ── 仓位信号 panel（两种模式都显示）──
        sig = stk.get("signal") or {}
        sig_reasons = sig.get("reasons") or []
        if sig_reasons:
            mult = sig.get("multiplier", 1.0) or 1.0
            mult_color = C_UP if mult >= 1.15 else (C_DOWN if mult <= 0.85 else C_MUTED)
            mult_label = "加成" if mult > 1.0 else ("减成" if mult < 1.0 else "中性")
            s_sig_h = ParagraphStyle("sigh", fontName=font_b, fontSize=9, leading=12,
                                      textColor=C_ACCENT)
            s_sig_mult = ParagraphStyle("sigm", fontName=font_b, fontSize=11, leading=14,
                                         textColor=mult_color, alignment=2)
            s_sig_reason = ParagraphStyle("sigr", fontName=font_n, fontSize=9, leading=13,
                                           textColor=C_TEXT)
            mult_text = f"×{mult:.2f}（仓位{mult_label}）" if mult > 0 else "0%（不持有）"
            head = Table([[
                Paragraph("仓位信号 · POSITION SIGNAL", s_sig_h),
                Paragraph(mult_text, s_sig_mult),
            ]], colWidths=[CONTENT_W * 0.55, CONTENT_W * 0.45])
            head.setStyle(TableStyle([
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ]))
            # 原因列表（分两列展示更紧凑）
            reasons_per_col = (len(sig_reasons) + 1) // 2
            col_left = sig_reasons[:reasons_per_col]
            col_right = sig_reasons[reasons_per_col:]
            reasons_tbl = Table([[
                [Paragraph(escape_xml(r), s_sig_reason) for r in col_left] or [Paragraph("", s_sig_reason)],
                [Paragraph(escape_xml(r), s_sig_reason) for r in col_right] or [Paragraph("", s_sig_reason)],
            ]], colWidths=[CONTENT_W / 2 - 2*mm, CONTENT_W / 2 - 2*mm])
            reasons_tbl.setStyle(TableStyle([
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 8),
            ]))
            sig_inner = Table([[head], [Spacer(1, 4)], [reasons_tbl]], colWidths=[CONTENT_W])
            sig_inner.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#FFF8F1")),
                ("LINEBEFORE", (0, 0), (0, -1), 2, C_ACCENT),
                ("BOX", (0, 0), (-1, -1), 0.4, C_ACC_LN),
                ("LEFTPADDING", (0, 0), (-1, -1), 12),
                ("RIGHTPADDING", (0, 0), (-1, -1), 12),
                ("TOPPADDING", (0, 0), (-1, -1), 8),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
            ]))
            story.append(Spacer(1, 4 * mm))
            story.append(sig_inner)

        # ── 催化剂事件区（两种模式都显示）──
        catalysts = stk.get("catalysts") or {}
        cat_items = catalysts.get("items") or []
        if cat_items:
            CAT_LABEL = {
                "earnings": "财报", "shareholding": "增减持", "operations": "经营",
                "personnel": "高管", "dividend": "分红", "warning": "风险", "other": "其他",
            }
            CAT_COLOR = {
                "earnings": C_UP, "shareholding": C_ACCENT, "operations": C_INK,
                "personnel": C_TEXT, "dividend": C_UP, "warning": C_DOWN, "other": C_FAINT,
            }
            cat_counts = catalysts.get("counts") or {}
            s_cat_h = ParagraphStyle("cath", fontName=font_b, fontSize=9, leading=12,
                                      textColor=C_ACCENT)
            pills = []
            for cat, n in cat_counts.items():
                label = CAT_LABEL.get(cat, cat)
                clr = CAT_COLOR.get(cat, C_FAINT)
                pills.append(f"<font color='{clr.hexval()}'><b>{label} {n}</b></font>")
            pills_p = Paragraph("&nbsp;&nbsp;".join(pills) if pills else "—",
                                 ParagraphStyle("catp", fontName=font_n, fontSize=9, leading=12,
                                                 textColor=C_TEXT))
            # 紧凑事件表
            s_ctx_mut = ParagraphStyle("ctm", fontName=font_n, fontSize=8.5, leading=12,
                                        textColor=C_TEXT)
            s_ctx_ink = ParagraphStyle("cti", fontName=font_n, fontSize=8.5, leading=12,
                                        textColor=C_INK)
            priority = ["warning", "earnings", "operations", "shareholding", "dividend", "personnel", "other"]
            sorted_items = sorted(cat_items, key=lambda it: priority.index(it.get("category", "other")))
            cat_rows = [["日期", "类别", "事件标题"]]
            for it in sorted_items[:6]:
                cat = it.get("category", "other")
                cat_label = CAT_LABEL.get(cat, cat)
                clr = CAT_COLOR.get(cat, C_FAINT)
                cat_style = ParagraphStyle(f"catcell_{cat}", fontName=font_b, fontSize=8,
                                            leading=11, textColor=clr, alignment=1)
                cat_rows.append([
                    Paragraph(escape_xml(it.get("date", "—")), s_ctx_mut),
                    Paragraph(escape_xml(cat_label), cat_style),
                    Paragraph(escape_xml(it.get("title", "")), s_ctx_ink),
                ])
            cat_tbl = Table(cat_rows, colWidths=[20*mm, 18*mm, CONTENT_W - 44*mm])
            cat_tbl.setStyle(TableStyle([
                ("FONTNAME", (0, 0), (-1, 0), font_b),
                ("FONTSIZE", (0, 0), (-1, 0), 7.5),
                ("TEXTCOLOR", (0, 0), (-1, 0), C_MUTED),
                ("LINEBELOW", (0, 0), (-1, 0), 0.4, C_RULE),
                ("LINEBELOW", (0, 1), (-1, -1), 0.2, C_BORDER),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]))
            story.append(Spacer(1, 4 * mm))
            story.append(KeepTogether([
                Paragraph(f"近 30 天催化剂事件 · {len(cat_items)} 条", s_cat_h),
                Spacer(1, 2),
                pills_p,
                Spacer(1, 3),
                cat_tbl,
            ]))

        # ── 诊股专属：深度上下文（机构评级 / 财报趋势 / 近期新闻）──
        deep_ctx = stk.get("_deep_context")
        if deep_ctx:
            story.extend(_render_deep_context(
                deep_ctx,
                styles=(s_dim_label, s_body, s_small, s_comm_h),
                fonts=(font_n, font_b),
                colors=(C_INK, C_TEXT, C_MUTED, C_FAINT, C_ACCENT, C_ACC_BG,
                         C_ACC_LN, C_UP, C_DOWN, C_BORDER, C_RULE),
                content_w=CONTENT_W, escape=escape_xml,
            ))

        # 股票之间分隔
        if stk_idx < len(data.get("stocks", [])):
            story.append(PageBreak())

    # ─── 尾部 ───
    story.append(Spacer(1, 12 * mm))
    story.append(HRFlowable(width=CONTENT_W, thickness=0.4, color=C_BORDER,
                            spaceBefore=0, spaceAfter=8))
    story.append(Paragraph(f"<i>{DISCLAIMER}</i>", s_disc_end))

    doc.build(story)
    return path


# ════════════════════════════════════════
# 诊股专属：深度上下文（机构评级 / 财报趋势 / 近期新闻）
# ════════════════════════════════════════
def _render_deep_context(ctx, *, styles, fonts, colors, content_w, escape):
    """
    ctx 结构（来自 /api/commentary?mode=deep 时的 _deep_context）：
      - rating: { consensus:{bullish,neutral,bearish}, items:[{date,institute,rating,target}] }
      - earnings_trend: { trend:[{period,revenue,revenue_yoy,profit,profit_yoy,roe}] }
      - news: { items:[{title,time,source,brief}] }
    """
    from reportlab.platypus import Paragraph, Spacer, Table, TableStyle, KeepTogether
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm

    s_dim_label, s_body, s_small, s_comm_h = styles
    font_n, font_b = fonts
    (C_INK, C_TEXT, C_MUTED, C_FAINT, C_ACCENT, C_ACC_BG,
     C_ACC_LN, C_UP, C_DOWN, C_BORDER, C_RULE) = colors

    pieces = []
    pieces.append(Spacer(1, 6 * mm))

    s_section_h = ParagraphStyle("dctxh", fontName=font_b, fontSize=11, leading=14,
                                  textColor=C_ACCENT)
    s_section_kicker = ParagraphStyle("dctxk", fontName=font_n, fontSize=7.5, leading=10,
                                       textColor=C_MUTED)
    s_ctx_cell = ParagraphStyle("dcc",  fontName=font_n, fontSize=8.5, leading=12,
                                 textColor=C_INK)
    s_ctx_cell_mut = ParagraphStyle("dccm", fontName=font_n, fontSize=8.5, leading=12,
                                     textColor=C_TEXT)
    s_news_title = ParagraphStyle("dnt", fontName=font_b, fontSize=9.5, leading=14,
                                   textColor=C_INK)
    s_news_meta = ParagraphStyle("dnm", fontName=font_n, fontSize=7.5, leading=10,
                                  textColor=C_MUTED)
    s_news_brief = ParagraphStyle("dnb", fontName=font_n, fontSize=8.5, leading=13,
                                   textColor=C_TEXT)

    # ── 机构评级 ────────────────────────────────
    rating = (ctx or {}).get("rating") or {}
    consensus = rating.get("consensus") or {}
    rating_items = rating.get("items") or []
    if consensus or rating_items:
        # 一致预期 pill
        bull = consensus.get("bullish") or 0
        neut = consensus.get("neutral") or 0
        bear = consensus.get("bearish") or 0
        pill_html = (
            f"<font color='{C_UP.hexval()}'><b>买入/增持 {bull}</b></font>"
            f"&nbsp;&nbsp;<font color='{C_MUTED.hexval()}'>中性 {neut}</font>"
            f"&nbsp;&nbsp;<font color='{C_DOWN.hexval()}'>减持 {bear}</font>"
        )
        pieces.append(Paragraph("INSTITUTIONAL  ·  RATING", s_section_kicker))
        pieces.append(Paragraph("机构评级 · 近 30 条", s_section_h))
        pieces.append(Spacer(1, 1))
        pieces.append(Paragraph(pill_html, s_body))
        pieces.append(Spacer(1, 3 * mm))

        if rating_items:
            rows = [["日期", "机构", "评级", "目标价"]]
            for it in rating_items[:10]:
                target = it.get("target", "")
                target = "—" if not target or str(target).lower() == "nan" else str(target)
                rows.append([
                    Paragraph(escape(it.get("date", "—")), s_ctx_cell_mut),
                    Paragraph(escape(it.get("institute", "")), s_ctx_cell),
                    Paragraph(escape(it.get("rating", "")), s_ctx_cell),
                    Paragraph(escape(target), s_ctx_cell_mut),
                ])
            rate_tbl = Table(rows, colWidths=[22*mm, 78*mm, 36*mm, 32*mm])
            rate_tbl.setStyle(TableStyle([
                ("FONTNAME", (0, 0), (-1, 0), font_b),
                ("FONTSIZE", (0, 0), (-1, 0), 7.5),
                ("TEXTCOLOR", (0, 0), (-1, 0), C_MUTED),
                ("LINEBELOW", (0, 0), (-1, 0), 0.4, C_RULE),
                ("LINEBELOW", (0, 1), (-1, -1), 0.2, C_BORDER),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]))
            pieces.append(rate_tbl)
        pieces.append(Spacer(1, 6 * mm))

    # ── 财报趋势 ────────────────────────────────
    trend = ((ctx or {}).get("earnings_trend") or {}).get("trend") or []
    if trend:
        pieces.append(Paragraph("EARNINGS  ·  TREND", s_section_kicker))
        pieces.append(Paragraph("近 5 期财报趋势", s_section_h))
        pieces.append(Spacer(1, 3 * mm))

        rows = [["报告期", "营收", "营收同比", "净利", "净利同比", "ROE"]]
        for q in trend:
            rows.append([
                Paragraph(escape(q.get("period", "—")),      s_ctx_cell_mut),
                Paragraph(escape(q.get("revenue", "—")),      s_ctx_cell),
                Paragraph(escape(q.get("revenue_yoy", "—")),  s_ctx_cell_mut),
                Paragraph(escape(q.get("profit", "—")),       s_ctx_cell),
                Paragraph(escape(q.get("profit_yoy", "—")),   s_ctx_cell_mut),
                Paragraph(escape(q.get("roe", "—")),          s_ctx_cell_mut),
            ])
        tr_tbl = Table(rows, colWidths=[26*mm, 28*mm, 22*mm, 28*mm, 22*mm, 22*mm])
        tr_tbl.setStyle(TableStyle([
            ("FONTNAME", (0, 0), (-1, 0), font_b),
            ("FONTSIZE", (0, 0), (-1, 0), 7.5),
            ("TEXTCOLOR", (0, 0), (-1, 0), C_MUTED),
            ("LINEBELOW", (0, 0), (-1, 0), 0.4, C_RULE),
            ("LINEBELOW", (0, 1), (-1, -1), 0.2, C_BORDER),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 4),
            ("RIGHTPADDING", (0, 0), (-1, -1), 4),
            ("TOPPADDING", (0, 0), (-1, -1), 5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ]))
        pieces.append(tr_tbl)
        pieces.append(Spacer(1, 6 * mm))

    # 催化剂事件已在主流程渲染（两种模式都显示），此处不再重复

    # ── 近期新闻 ────────────────────────────────
    news_items = ((ctx or {}).get("news") or {}).get("items") or []
    if news_items:
        pieces.append(Paragraph("RECENT  ·  NEWS", s_section_kicker))
        pieces.append(Paragraph(f"近期新闻 · {len(news_items)} 条", s_section_h))
        pieces.append(Spacer(1, 3 * mm))

        for n in news_items:
            title = escape(n.get("title", ""))
            time_s = escape(n.get("time", ""))
            src = escape(n.get("source", ""))
            brief = escape(n.get("brief", ""))
            meta = time_s + (("  ·  " + src) if src else "")
            block = [Paragraph(title, s_news_title)]
            if meta:
                block.append(Paragraph(meta, s_news_meta))
            if brief:
                block.append(Spacer(1, 1.5))
                block.append(Paragraph(brief, s_news_brief))
            block.append(Spacer(1, 3 * mm))
            pieces.append(KeepTogether(block))

    return pieces
