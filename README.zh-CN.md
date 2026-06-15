# 🐂 A 股牛牛

> **本地诊股 + 持仓管理 + 盘后复盘 + 策略筛选——你的 A 股 Daily Driver，全部在浏览器里，不登录、不上传、不联网买数据。**
> 5 大功能页、三档仓位并列、4 个技术指标副图、5 类暴雷前兆扫描、AI 反方表点评、完整 PDF 报告。

[English](./README.md) · [简体中文](./README.zh-CN.md)

[![License: PolyForm-NC-1.0.0](https://img.shields.io/badge/License-PolyForm--NC--1.0.0-blue.svg)](./LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](https://www.python.org/downloads/)

---

## 🎯 项目定位

不是炒股软件，不是量化平台，不是免费午餐。

是一个**给自己用的本地 A 股工作台**——把散户在「同花顺/雪球/东财」里要点 30 下才能拼起来的指标，**一次性算清楚**；把持仓、自选、交易流水、暴雷前兆**一起管起来**；每天盘后用大盘 + 板块 + 龙虎榜 + AI 总结**一句话复盘**。

跑在你自己电脑上，看板不联网、不留痕，PDF 报告本地生成。

## 📊 5 个功能页

| Tab | 用途 | 核心能力 |
|-----|------|----------|
| **资产配置** | 多股建仓 | 五维评分 + 三层信号仓位 + AI 组合点评 + PDF 报告 |
| **诊股** | 单股深挖（1-5 只并发） | 五维深度评分 + **完整 K 线（蜡烛 + MA + 成交量）+ RSI/MACD/KDJ/BOLL 副图 tab 切换** + AI 三段式反方表 |
| **我的** | 持仓 + 自选 daily driver | 加权平均成本、ghost 清仓、30 日 sparkline、**交易流水 + 重算**、5 类暴雷前兆扫描、板块筛选 |
| **复盘** | 盘后一句话 | 大盘指数 + 涨跌家数 + 板块涨跌 + 资金流向 + 龙虎榜 + 我的异动 + **AI 一句话总结**，30 天历史快照 |
| **筛选** | 价值观策略 | 8 套预设策略（业绩预增加速器 / 龙虎榜机构买入 / 业绩预亏雷区 / 大单封板 等），秒级响应 |

每页都做了**字段级错误提示**——某个数据源失败时显示带 tooltip 的徽章，永远不静默吞错。

## ✨ 核心特性

### 数据层：多源直连，绕开封装
- K 线走腾讯 `web.ifzq.gtimg.cn`（~2s/股，无限速）
- 主力资金走新浪 `MoneyFlow.ssi_ssfx_flzjtj`（单次 HTTP，~600ms）
- 现价/名称/成交额走新浪 `sinajs` 批量接口（一次拉所有持仓）
- 备 1 备 2 各一层 fallback，akshare 是兜底而不是主力

### 信号层：三层叠加，不是单一公式
```
基础权重（评分加权 / 等权 / 风险）
  × 个股微观信号（综合星级 + 主力资金 + 催化剂 + 上行空间）
  → 重归一化
  × 大盘宏观系数（沪深 300 PE 分位 + 上证 RSI）
  → 单股 cap（浅 10% / 中 20% / 深 30%）
```

### 输出层：三档并列，PDF 美观
- **浅档 cap 10%** + 整体激进度 0.65：刚开始研究，仓位保守
- **中档 cap 20%** + 整体激进度 1.00：常规研究覆盖度
- **深档 cap 30%** + 整体激进度 1.40：深入研究的少数标的允许重仓

每张明细表的指标都带 **证据等级徽章**（硬 / 中 / 弱），告诉你哪些数字可以信、哪些只是参考。

### 持仓管理：交易流水 + 重算
- 自选 ⊇ 持仓 不变量：加仓自动镜像到自选，清仓后看好理由不丢
- 加权平均成本自动计算；同日清仓重购走 **ghost 记录**，已实现盈亏不清零
- 单独的**交易流水表**作为原始事实层；可补录历史 + 一键「从流水重算」覆盖持仓快照
- 当天建仓的「今日盈亏」用 cost_price 而非 prev_close 作起点，避免虚假浮亏

### 暴雷前兆：5 类信号扫描
进我的页时自动扫一遍持仓 + 自选，命中即在顶部 banner 提示，详情含数额、占比、报告期：

| 类型 | 触发条件 |
|------|----------|
| **release** | 未来 60 天内有限售股解禁 |
| **forecast** | 最新业绩预告 = 预减/预亏/首亏/续亏 |
| **reduction** | 近 30 天有大股东减持公告 |
| **goodwill** | 商誉 / 归母净资产 > 30% |
| **fund_outflow** | 主力资金连续 N 日大幅净流出 |

### 技术指标：4 个副图 tab
诊股结果页除完整 K 线（蜡烛 + MA5/10/20 + 成交量）外，副图可点击 tab 切换：

- **RSI(14)** — 紫色折线 + 70/30 虚线参考
- **MACD(12,26,9)** — DIF/DEA 双线 + HIST 红绿柱
- **KDJ(9,3,3)** — K/D/J 三线（国内通行 SMA 1:2 加权口径）
- **BOLL(20,2)** — 上中下三轨叠在主 K 线（中轨虚线区分 MA20）

纯前端计算，不增加后端节流压力。指标**只展示不参与评分**——保留 Serenity 基本面方法论的纯粹性。

### AI 点评：强制反方表
深度模式的 SYSTEM_PROMPT 强制要求大模型写 **3 条具体证伪条件**——「如果 X 发生了，论点就破了」。借鉴的是 Reddit/X 上「白毛股神」的 Serenity 供应链瓶颈方法论。

复盘页另有一个 110-160 字的**一句话总结** prompt，硬约束「不出现买卖建议」（合规红线）。

## 🖼 截图预览

![资产配置结果——大盘信号 + 三档仓位](docs/screenshots/04-allocation-result.png)
*资产配置结果页：顶部大盘信号 banner（沪深 300 PE 分位 / 上证 RSI / 建议仓位系数），下方是浅/中/深三档仓位并列展示。*

<details>
<summary><b>查看更多截图</b>（点开展开）</summary>

<table>
  <tr>
    <td width="50%"><img src="docs/screenshots/01-allocation-input.png" alt="资产配置输入"/></td>
    <td width="50%"><img src="docs/screenshots/03-diagnose-result.png" alt="单股诊股结果"/></td>
  </tr>
  <tr>
    <td align="center"><sub>资产配置页 · 输入</sub></td>
    <td align="center"><sub>单股深度诊断（贵州茅台 600519）</sub></td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/05-allocation-schemes.png" alt="方案明细"/></td>
    <td><img src="docs/screenshots/02-diagnose-input.png" alt="诊股输入"/></td>
  </tr>
  <tr>
    <td align="center"><sub>风险加权 &amp; 评分加权方案，含计算方法说明</sub></td>
    <td align="center"><sub>诊股页 · 输入</sub></td>
  </tr>
  <tr>
    <td colspan="2" align="center"><img src="docs/screenshots/06-mobile.jpg" alt="手机端" width="40%"/></td>
  </tr>
  <tr>
    <td colspan="2" align="center"><sub>手机端布局（同 WiFi 手机访问）</sub></td>
  </tr>
</table>

</details>

## 🚀 快速开始

```bash
# 1. 克隆
git clone https://github.com/iamzayne/a-stock-niuniu.git
cd a-stock-niuniu

# 2. 安装依赖
pip install -r requirements.txt
# 或注册 niuniu 命令：
pip install -e .

# 3. 配置 LLM key（用于生成 AI 点评）
cp .env.example .env
# 编辑 .env，填入你的 DeepSeek / Moonshot / OpenAI key

# 4. 启动
python main.py           # 或：niuniu serve
```

浏览器访问 `http://127.0.0.1:8000`。同 WiFi 的手机用 `http://<电脑IP>:8000`（`ifconfig | grep "inet "` 查电脑 IP）。

> ⏱ 启动后约 15-30 秒后台预热缓存（沪深名称 5000+ 条 / 质押 2200+ 条 / 龙虎榜 1500+ 条）。UI 立刻可用，预热期间个别指标会渐进补齐。

## 💻 CLI

除浏览器界面外，也提供命令行入口：

```bash
niuniu serve                    # 启动 Web 服务（等价于 uvicorn main:app）
niuniu serve --port 9000 --no-reload

niuniu diagnose 600519                          # 命令行诊一只股，JSON 出 stdout
niuniu diagnose 600519 --pdf maotai.pdf         # 直接出 PDF
niuniu diagnose 600519 000001 300750            # 多只一起诊

niuniu allocate --budget 100000 \
                --codes 600519,000001,300750 \
                --pdf plan.pdf                  # 跑资产配置 + 出报告

niuniu version
```

## 🧠 五维评分 + 三层仓位

**五维评分**（每维 0-5 星，加权合成综合星级）：

| 维度 | 权重 | 关键指标 |
|------|------|----------|
| 基本面 | 20% | ROE 三年均值、营收增长、PE/PB 分位、行业 PE 对比 |
| 资金流 | 20% | 主力净流入、北向持股变化、融资余额 |
| 技术面 | 20% | RSI、换手率、60 日收益波动率 |
| 风险 | 20% | 质押比例、商誉/净资产、ST 标记 |
| 流动性 | 20% | 60 日日均成交额、流通市值 |

**三层仓位信号**：

```
基础权重 × 个股 multiplier(0.30-1.60) × 大盘 coef(0.10-0.95) × 深度激进度
  → 重归一化 → 单股 cap → 多余部分转为现金
```

- 大盘 coef：CSI300 PE 分位 < 30% × 0.90 / 30-50% × 0.70 / 50-70% × 0.55 / 70-85% × 0.40 / > 85% × 0.25；RSI < 30 +0.10 / > 70 -0.10
- 个股 multiplier：综合星级、主力资金、催化剂类型、目标价上行空间共同决定
- 深度档：浅 0.65× / 中 1.00× / 深 1.40× 整体激进度系数

## 📦 数据源

所有数据均来自**公开行情接口**，无需购买 API：

| 字段 | 主源 | 备 1 | 备 2 |
|------|------|------|------|
| K 线 | 腾讯 `web.ifzq.gtimg.cn` | EM `stock_zh_a_hist` | 新浪日线 |
| 主力资金 | 新浪 `MoneyFlow.ssi_ssfx_flzjtj` | EM `push2his` | akshare |
| 现价/名称/成交额 | 新浪 `sinajs` 批量 | EM bid-ask | — |
| 估值 PE/PB | EM `stock_value_em` | — | — |
| ROE/财务 | akshare `stock_financial_analysis_indicator` | — | — |
| 行业 PE 对比 | 巨潮 `stock_industry_pe_ratio_cninfo` | — | — |
| 催化剂公告 | EM `np-anotice-stock` | — | — |
| 商誉 | EM F10 `ZcfzbAjaxNew`（Z 大写！） | — | — |
| 北向 | EM `stock_hsgt_individual_detail_em` | — | — |
| 龙虎榜/质押 | 启动缓存 + 磁盘持久化 | — | — |
| 大盘指数（复盘） | 新浪 `sinajs` | — | — |
| 涨跌家数（复盘） | akshare `stock_market_activity_legu` | — | — |
| 板块涨跌（复盘） | akshare `stock_board_industry_summary_ths`（同花顺） | — | — |
| 涨停股池 / 连板（复盘 + 筛选） | akshare `stock_zt_pool_em` | — | — |
| 业绩预告（风险 + 筛选） | akshare `stock_yjyg_em` | — | — |
| 解禁明细（风险） | akshare `stock_restricted_release_detail_em` | — | — |
| 大股东减持（风险） | akshare 沪市 sse / 北交所 bse | — | — |
| 户数变化（风险） | EM datacenter `stock_zh_a_gdhs_detail_em` | — | — |

**磁盘缓存**采用「锚点新鲜度」策略——不是简单倒计时，而是按数据源真实更新节奏：龙虎榜对齐交易日 17:30、股票名称对齐周一 09:00、质押对齐季度披露日（3/1、6/1、9/1、12/1）。复盘页和风险扫描共用「最近 15:00 收盘」锚点，盘后才会重拉。

## 💾 本地存储

所有持仓 / 自选 / 流水 / 复盘历史 / 风险扫描 / 分享 token 共享一个 SQLite 文件：`.cache/holdings.db`。

```
holdings       — 持仓 + 自选（自选 ⊇ 持仓 不变量）
transactions   — 交易流水（原始事实层）
dashboards     — 30 天复盘快照（含 AI 总结）
risk_scans     — 风险扫描快照
shared_reports — 分享 token（30 天过期）
```

`.cache/` 默认在 `.gitignore` 里，删了就重置。

## ⚠️ 免责声明

本工具基于**公开市场数据**的**量化参考输出**，**不构成任何投资建议**。

- 不保证数据准确性与时效性
- 不保证模型评分的预测能力
- 不构成买卖、持有或处置任何金融工具的建议
- **使用者自行承担所有决策结果与风险**

作者在开发期间不基于本工具的输出进行任何投资决策。**Use at your own risk.**

## 📜 许可证 — 个人免费 / 商用需授权

本项目采用 **[PolyForm Noncommercial 1.0.0](./LICENSE)** 协议：

- ✅ **个人使用免费**：研究、学习、私人娱乐、爱好项目、非商业研究均可自由使用、修改、分发
- ✅ **非营利组织免费**：慈善 / 教育 / 公共研究 / 公共安全 / 环境保护 / 政府机构均可使用
- ❌ **商业使用需另行授权**：任何带有商业目的的使用（包括但不限于公司内部使用、对外提供服务、二次封装出售、SaaS 部署）请联系作者获取商业授权

**商业授权联系**：在 [Issues](https://github.com/iamzayne/a-stock-niuniu/issues) 提一个标题以「[商业授权]」开头的 issue。

## 🙏 致谢

- 方法论灵感来自社区（Reddit/X）传播的「白毛股神」Serenity 供应链瓶颈投资方法
- 数据库：[akshare](https://github.com/akfamily/akshare) 及对 腾讯 / 新浪 / 东方财富 公开接口的直连
- AI 点评：任何 OpenAI 格式 LLM 服务（推荐 DeepSeek，中文性价比高）

## 🤝 贡献

欢迎 Issue 和 PR。重大改动请先开 Issue 讨论。

**禁止提交**：埋点、广告、任何破坏本地优先 / 不联网外部服务承诺的代码。
