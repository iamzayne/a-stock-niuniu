import os

# ============================================================
# 全局可调常量 — 所有参数集中在此文件修改，无需改动其他代码
# ============================================================

# ---- LLM API 配置（兼容所有 OpenAI 格式服务，如 DeepSeek / Moonshot / OpenAI）----
# 从环境变量读取；推荐复制 .env.example 为 .env 后填写
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "https://api.deepseek.com/v1")
LLM_API_KEY  = os.getenv("LLM_API_KEY", "")
LLM_MODEL    = os.getenv("LLM_MODEL", "deepseek-chat")
LLM_TIMEOUT  = int(os.getenv("LLM_TIMEOUT", "30"))   # 秒

# ---- 五维诊断评分权重（必须合计 = 1.0）----
WEIGHT_FUNDAMENTAL  = 0.20
WEIGHT_CAPITAL_FLOW = 0.20
WEIGHT_TECHNICAL    = 0.20
WEIGHT_RISK         = 0.20
WEIGHT_LIQUIDITY    = 0.20

# ---- 交易成本 ----
COMMISSION_RATE  = 0.00025   # 万2.5（双向）
COMMISSION_MIN   = 5.0       # 最低5元
STAMP_DUTY_SELL  = 0.0005    # 卖出印花税 0.05%（买入免征）
TRANSFER_FEE_SH  = 0.00001   # 沪市过户费 0.001%（深市无）

# ---- 流动性否决阈值 ----
LIQUIDITY_VETO_DAILY_WAN  = 500    # 近60日日均成交额 < 500万元 → 直接否决
LIQUIDITY_WARN_DAILY_WAN  = 2000   # 近60日日均成交额 < 2000万元 → 降权警示
LIQUIDITY_VETO_CIRC_YI    = 3.0    # 流通市值 < 3亿元 → 直接否决

# ---- 风险否决阈值 ----
PLEDGE_VETO_RATIO  = 0.80    # 质押比例 > 80% → 一票否决
PLEDGE_WARN_RATIO  = 0.50    # 质押比例 > 50% → 风险提示
PLEDGE_MILD_RATIO  = 0.30    # 质押比例 > 30% → 轻度提示
GOODWILL_WARN_RATIO = 0.30   # 商誉/净资产 > 30% → 风险提示
GOODWILL_MILD_RATIO = 0.15   # 商誉/净资产 > 15% → 轻度提示

# ---- 技术面阈值 ----
RSI_OVERBOUGHT = 70
RSI_OVERSOLD   = 30

# ---- 综合评分低星预警阈值 ----
LOW_SCORE_WARN = 2.5   # 综合星级 < 2.5 → 卡片旁标"建议下调"

# ---- 历史数据天数 ----
HIST_DAYS = 90   # 获取近N个交易日历史（内部多取1.8倍保证60交易日）
