# 🐂 A-Stock Niuniu

> **A local-first A-share daily driver: diagnose, portfolio management, post-close review, and value-driven screening — all in your browser, no login, no upload.**
> 5 functional pages, three-tier position sizing, 4 technical indicators (RSI/MACD/KDJ/BOLL), 5-category risk inbox, AI commentary with a built-in falsification section, pretty PDF reports.

[English](./README.md) · [简体中文](./README.zh-CN.md)

[![License: PolyForm-NC-1.0.0](https://img.shields.io/badge/License-PolyForm--NC--1.0.0-blue.svg)](./LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](https://www.python.org/downloads/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.110+-009688.svg)](https://fastapi.tiangolo.com/)

---

## 📊 5 functional pages

| Tab | Purpose | Core capabilities |
|-----|---------|-------------------|
| **Allocation** | Build a multi-stock portfolio | 5-dimension scoring + three-tier position sizing + AI portfolio commentary + PDF report |
| **Diagnose** | Deep-dive single stocks (1-5 concurrent) | 5-dimension deep scoring + **full kline (candles + MAs + volume) + RSI/MACD/KDJ/BOLL sub-chart tabs** + AI three-paragraph falsification commentary |
| **My** | Portfolio + watchlist daily driver | Weighted-avg cost, ghost-record liquidation, 30-day sparklines, **transaction log + replay**, 5-category risk inbox, sector chips |
| **Review** | Post-close one-liner | Indices + breadth + sectors + capital flow + LHB + your-watchlist movers + **AI one-liner**, 30-day history snapshots |
| **Screener** | Value-driven strategies | 8 preset strategies (earnings-growth accelerator / LHB institutional buy / earnings-warning trap / big-seal limit-up / etc.), sub-second response |

Every page does **field-level error reporting** — when a data source fails, a tooltip badge tells you exactly which one and why; never silent.

## ✨ Highlights

- **Multi-source data, zero-API-key** — direct calls to Tencent kline / Sina money-flow / EM datacenter, with 3-tier fallback per field.
- **Three-tier position sizing** — every recommended portfolio shown at *shallow / medium / deep* research depth in parallel, with single-stock caps of 10% / 20% / 30%.
- **Three signal layers** — macro (CSI 300 PE percentile × RSI) × micro (capital flow, catalysts, target upside) × research-depth aggressiveness coefficient.
- **Evidence-graded indicators** — every metric tagged `strong / medium / weak`, rendered as badges in both the web UI and the PDF.
- **AI commentary with a falsification section** — deep mode prompts force the model to write 3 concrete invalidation conditions ("if X happens, your thesis is dead"). Inspired by the Serenity methodology.
- **Transaction-log-backed positions** — buy/sell writes a row; weighted-avg cost auto-computed; same-day liquidation-then-rebuy keeps the realized P/L via ghost records; you can backfill history and replay to overwrite the snapshot.
- **5-category risk inbox** — every visit to *My* scans your holdings for `release / forecast / reduction / goodwill / fund_outflow` triggers and surfaces a top banner.
- **Local-first** — runs on `127.0.0.1`, your watchlist never leaves your machine. Phone-on-same-WiFi access supported.
- **Pretty PDF reports** — three-tier allocation table side-by-side, evidence badges, capital signal panel, catalyst timeline, institutional ratings + earnings trend + recent news for deep dives.

## 🖼 Preview

![Portfolio allocation result with three-tier sizing](docs/screenshots/04-allocation-result.png)
*Portfolio allocation result — macro-signal banner (CSI 300 PE percentile / SSE RSI / position coefficient) on top, then the three-tier (shallow / medium / deep) position table side-by-side.*

<details>
<summary><b>More screenshots</b> (click to expand)</summary>

<table>
  <tr>
    <td width="50%"><img src="docs/screenshots/01-allocation-input.png" alt="Allocation input"/></td>
    <td width="50%"><img src="docs/screenshots/03-diagnose-result.png" alt="Single-stock diagnosis"/></td>
  </tr>
  <tr>
    <td align="center"><sub>Allocation page — input</sub></td>
    <td align="center"><sub>Single-stock deep diagnosis (Kweichow Moutai)</sub></td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/05-allocation-schemes.png" alt="Scheme details"/></td>
    <td><img src="docs/screenshots/02-diagnose-input.png" alt="Diagnose input"/></td>
  </tr>
  <tr>
    <td align="center"><sub>Risk-weighted &amp; score-weighted schemes, with computation method</sub></td>
    <td align="center"><sub>Diagnose page — input</sub></td>
  </tr>
  <tr>
    <td colspan="2" align="center"><img src="docs/screenshots/06-mobile.jpg" alt="Mobile" width="40%"/></td>
  </tr>
  <tr>
    <td colspan="2" align="center"><sub>Mobile layout (same-WiFi phone access)</sub></td>
  </tr>
</table>

</details>

## 🚀 Quick Start

```bash
# 1. Clone
git clone https://github.com/iamzayne/a-stock-niuniu.git
cd a-stock-niuniu

# 2. Install
pip install -r requirements.txt
# (or, with CLI entry point registered:)
pip install -e .

# 3. Configure your LLM key
cp .env.example .env
# Edit .env, fill in your DeepSeek / Moonshot / OpenAI key

# 4. Launch
python main.py            # or:  niuniu serve
```

Open `http://127.0.0.1:8000` in your browser. Phone on the same WiFi can access `http://<your-mac-ip>:8000`.

> Heads-up: the first 15-30s after startup is a one-time background cache warm-up (stock names / pledge ratios / dragon-tiger list, ~9,000 records combined). The UI is usable immediately; some indicators just back-fill as warm-up completes.

## 💻 CLI

```bash
niuniu serve                                       # Start web service
niuniu diagnose 600519 --pdf maotai.pdf            # Diagnose one stock, export PDF
niuniu allocate --budget 100000 --codes 600519,000001,300750 --pdf plan.pdf
niuniu version
```

## 🧠 What's it actually doing?

Five-dimension scoring + three-layer position model:

```
┌─────────────────────────────────────────────────────────────┐
│ Score (★ 0-5) = weighted avg of 5 dimensions                │
│   ├── Fundamentals   (ROE, revenue growth, valuation)       │
│   ├── Capital flow   (main capital netflow, northbound)     │
│   ├── Technicals     (RSI, turnover, 60d std)               │
│   ├── Risk           (pledge, goodwill, ST flags)           │
│   └── Liquidity      (avg daily turnover, circ. mkt cap)    │
└─────────────────────────────────────────────────────────────┘
            ↓
┌─────────────────────────────────────────────────────────────┐
│ Position = base × stock_signal × market_coef × depth_coef   │
│   then clamp to per-stock cap by research depth tier        │
└─────────────────────────────────────────────────────────────┘
```

See [README.zh-CN.md](./README.zh-CN.md) for the full design doc (the project documentation lives in Chinese).

## 📦 Data Sources

| Field | Primary | Fallback 1 | Fallback 2 |
|-------|---------|------------|------------|
| K-line | Tencent `web.ifzq.gtimg.cn` | EM `stock_zh_a_hist` | Sina daily |
| Main capital flow | Sina `MoneyFlow.ssi_ssfx_flzjtj` | EM `push2his` | akshare |
| Spot / name | Sina `sinajs` (batch) | EM bid-ask | — |
| ROE / financials | akshare `stock_financial_analysis_indicator` | — | — |
| Industry PE | CNINFO via akshare | — | — |
| Catalysts (announcements) | EM `np-anotice-stock` | — | — |
| Goodwill ratio | EM F10 `ZcfzbAjaxNew` | — | — |
| Northbound | EM `stock_hsgt_individual_detail_em` | — | — |
| Indices (review) | Sina `sinajs` | — | — |
| Breadth (review) | akshare `stock_market_activity_legu` | — | — |
| Sectors (review) | akshare `stock_board_industry_summary_ths` (THS) | — | — |
| Limit-up pool (review + screener) | akshare `stock_zt_pool_em` | — | — |
| Earnings warnings (risk + screener) | akshare `stock_yjyg_em` | — | — |
| Restricted release (risk) | akshare `stock_restricted_release_detail_em` | — | — |

All sources are public market data. No login, no API key required (except your own LLM key for AI commentary).

## 💾 Local storage

Everything lives in one SQLite file: `.cache/holdings.db`.

```
holdings       — portfolio + watchlist (watchlist ⊇ portfolio invariant)
transactions   — buy/sell rows as ground truth
dashboards     — 30-day review snapshots (incl. AI one-liner)
risk_scans     — risk inbox snapshots
shared_reports — share tokens (30-day expiry)
```

`.cache/` is gitignored; deleting it resets state.

## ⚠️ Disclaimer

This tool produces **quantitative references based on public market data**. It is **not investment advice**. Indicator accuracy and timeliness are not guaranteed. **All decisions and outcomes are entirely your own responsibility.**

The author does not hold positions in any stock based on output from this tool while developing it. Use at your own risk.

## 📜 License — Free for Personal Use, Commercial Requires Authorization

This project is licensed under **[PolyForm Noncommercial 1.0.0](./LICENSE)**:

- ✅ **Free** for personal use, hobby projects, research, education, and non-profit organizations
- ❌ **Commercial use requires separate authorization** (includes internal corporate use, providing services to third parties, repackaging into a paid product, SaaS deployment)

To inquire about a commercial license, open an issue prefixed with `[Commercial License]`.

## 🙏 Credits

- Methodology inspiration: the "Serenity supply-chain bottleneck" investment approach (community-shared on Reddit/X).
- Data libraries: [akshare](https://github.com/akfamily/akshare), and direct calls to Tencent / Sina / EastMoney public endpoints.
- AI commentary: any OpenAI-compatible LLM (DeepSeek / Moonshot / OpenAI / Qwen).

## 🤝 Contributing

Issues and PRs welcome. For non-trivial changes, open an issue first to discuss. Please don't submit changes that add tracking, ads, or anything that breaks the local-first guarantee.
