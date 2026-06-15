// ─────────────────────────────────────────────
// A股诊断系统 — 前端交互 + GSAP 动画
// ─────────────────────────────────────────────

const DIM_LABELS = {
  fundamental: "基本面",
  capital_flow: "资金面",
  technical: "技术面",
  risk: "风险面",
  liquidity: "流动性",
};

// ── 动态股票输入框 ──
function createStockRow(value = "") {
  const row = document.createElement("div");
  row.className = "stock-row";
  row.innerHTML = `
    <input class="stock-input field-input" type="text"
      placeholder="如 600519" maxlength="6"
      value="${value}"
      oninput="this.value=this.value.replace(/[^0-9]/g,'')"
    >
    <button class="remove-btn" aria-label="删除" onclick="removeStockRow(this)">−</button>
  `;
  return row;
}

function removeStockRow(btn) {
  const rows = document.querySelectorAll(".stock-row");
  if (rows.length <= 1) return; // 至少保留1个
  const row = btn.closest(".stock-row");
  gsap.to(row, {
    opacity: 0, x: -16, duration: 0.2, ease: "power1.in",
    onComplete: () => row.remove()
  });
}

// ─────────────────────────────────────────────
// 路由 / 视图切换
// ─────────────────────────────────────────────
const VIEW_META = {
  allocation: {
    sub: "五维量化评分 · 三套仓位方案 · AI 客观点评 · 全部本地运算",
  },
  diagnose: {
    sub: "单股深度评分 · 行业对比 · 财报趋势 · 新闻情绪 · AI 三段式点评",
  },
  my: {
    sub: "我的自选 + 持仓 · 看好理由记账 · 数据本地存储不上传",
  },
  review: {
    sub: "盘后大盘 + 板块 + 我的异动 · 历史 30 天可回看 · 数据按收盘锚点刷新",
  },
  screener: {
    sub: "6 套预设价值观策略 · 不是搜涨停股，是带主张地筛 · 一键加入自选",
  },
};

// 「我的」页全局状态。必须在 switchView 调用之前声明，否则首屏 #/my 命中 TDZ 报错。
let _myCurrentTab = "watchlist";
let _myLastSpot = {};        // code -> spot {price, change_pct, name}
let _myLastItems = [];       // 当前显示的列表数据，trade modal 用
let _myIndustryFilter = null;  // null = 全部
let _myEnrichInflight = false; // 防止反复触发 industry 补全
const _MY_CAPITAL_KEY = "ggi:my-capital";
const _MY_TAB_META = {
  watchlist: { label: "自选", emptyText: "自选" },
  portfolio: { label: "持仓", emptyText: "持仓" },
};

// 「复盘」页状态（同样需在 switchView 之前声明）
let _reviewCurrentDate = null;        // null = 最新交易日
let _reviewAvailableDates = [];       // 可选日期列表（最新在前）
let _reviewLoading = false;

// 业绩预告 cache（code → {type, change, reason, pub_date}）
let _myForecasts = {};

// K 线序列 cache（code → [{time, value}]）
let _myKlines = {};
const _MY_KLINE_DAYS = 30;

// 股东户数变化 cache（code → {change_pct, date, ...}）
let _myHolders = {};

function holdersBadgeHtml(code) {
  const h = _myHolders[code];
  if (!h || h.change_pct == null) return "";
  const pct = h.change_pct;
  // 户数变化 > 10% 才标识；< -10% = 筹码集中（利好），> 10% = 筹码分散（警示）
  if (Math.abs(pct) < 10) return "";
  if (pct < 0) {
    return `<span class="my-item-holders fc-up" title="股东户数 ${pct.toFixed(1)}% · 截止 ${h.date || ''}">筹码集中 ${pct.toFixed(1)}%</span>`;
  }
  return `<span class="my-item-holders fc-down" title="股东户数 +${pct.toFixed(1)}% · 截止 ${h.date || ''}">筹码分散 +${pct.toFixed(1)}%</span>`;
}

function haltedBadgeHtml(code) {
  const sp = _myLastSpot[code];
  if (sp && sp.is_halted) {
    return `<span class="my-item-halted">停牌</span>`;
  }
  return "";
}

// 业绩预告类型 → 徽章颜色
const _FORECAST_BADGE = {
  "预增":  { cls: "fc-up",    short: "预增" },
  "略增":  { cls: "fc-up",    short: "略增" },
  "续盈":  { cls: "fc-up",    short: "续盈" },
  "扭亏":  { cls: "fc-up",    short: "扭亏" },
  "预减":  { cls: "fc-down",  short: "预减" },
  "略减":  { cls: "fc-down",  short: "略减" },
  "预亏":  { cls: "fc-loss",  short: "预亏" },
  "续亏":  { cls: "fc-loss",  short: "续亏" },
  "首亏":  { cls: "fc-loss",  short: "首亏" },
};

function forecastBadgeHtml(code) {
  const f = _myForecasts[code];
  if (!f) return "";
  const meta = _FORECAST_BADGE[f.type];
  if (!meta) return "";
  const chg = f.change != null
    ? ` ${f.change > 0 ? "+" : ""}${f.change.toFixed(0)}%`
    : "";
  return `<span class="my-item-forecast ${meta.cls}" title="${escapeHtml(f.reason || '')}">${meta.short}${chg}</span>`;
}

// CSRC 行业名往往是 "金融业-货币金融服务" 这样的层级，截短便于 chip 显示
function shortIndustry(s) {
  if (!s) return "其他";
  const t = String(s).trim();
  if (!t) return "其他";
  const parts = t.split(/[-－]/);
  return (parts[parts.length - 1] || t).slice(0, 12);
}

// 通过代码判断市场分类（创业板 / 科创板 / 沪深主板 / 北证 / ETF / LOF）
function marketLabel(code) {
  const c = String(code || "").padStart(6, "0");
  // ETF / 基金（沪市）
  if (["510","511","512","513","515","516","518"].includes(c.slice(0,3))) return "ETF";
  if (c.startsWith("588")) return "ETF";          // 科创板 ETF
  if (c.startsWith("501")) return "LOF";
  // ETF / 基金（深市）
  if (c.startsWith("159")) return "ETF";
  if (["160","161","162","163","164","166","167","168","169"].includes(c.slice(0,3))) return "LOF";
  if (["184","500"].includes(c.slice(0,3))) return "封基";
  // 股票
  if (c.startsWith("300") || c.startsWith("301")) return "创业板";
  if (c.startsWith("688") || c.startsWith("689")) return "科创板";
  if (c.startsWith("8") || c.startsWith("4") || c.startsWith("9")) return "北交所";
  if (c.startsWith("60")) return "沪主板";
  if (c.startsWith("00") || c.startsWith("002") || c.startsWith("003")) return "深主板";
  return "";
}

// 市场分类 → 徽章 class（不同颜色）
function marketBadgeClass(label) {
  switch (label) {
    case "创业板":  return "mkt-cyb";
    case "科创板":  return "mkt-kcb";
    case "北交所":  return "mkt-bse";
    case "沪主板":  return "mkt-sh";
    case "深主板":  return "mkt-sz";
    case "ETF":     return "mkt-etf";
    case "LOF":     return "mkt-lof";
    case "封基":    return "mkt-fund";
    default:        return "mkt-default";
  }
}

function marketBadgeHtml(code) {
  const label = marketLabel(code);
  if (!label) return "";
  return `<span class="my-item-market ${marketBadgeClass(label)}">${label}</span>`;
}

function getCurrentView() {
  const h = location.hash || "#/allocation";
  if (h.includes("diagnose")) return "diagnose";
  if (h.includes("review"))   return "review";
  if (h.includes("screener")) return "screener";
  if (h.includes("my"))       return "my";
  return "allocation";
}

function switchView(view, opts = {}) {
  const all = ["allocation", "diagnose", "my", "review", "screener"];
  all.forEach(v => {
    const el = document.getElementById("view-" + v);
    if (!el) return;
    el.classList.toggle("is-hidden", v !== view);
    // 同时清掉 GSAP 可能遗留的 inline 隐身样式
    if (v === view) gsap.set(el, { clearProps: "opacity,transform,filter" });
  });
  document.querySelectorAll(".nav-tab").forEach(t => {
    t.classList.toggle("active", t.dataset.view === view);
  });
  const sub = document.getElementById("hero-sub");
  if (sub) sub.textContent = VIEW_META[view].sub;

  // 清空旧结果
  const res = document.getElementById("results-section");
  if (res) { res.style.display = "none"; res.innerHTML = ""; }

  // 「我的」和「复盘」都是数据列表页，关掉背景光晕动画 + 卡片 backdrop-filter
  // 防卡顿（同 results-shown 模式）
  document.body.classList.toggle("view-my-active", view === "my");
  document.body.classList.toggle("view-review-active", view === "review");

  // 进入「我的」页：加载列表 + 资本栏显隐 + 风险扫描 + 业绩预告 + 筹码 + K 线
  if (view === "my" && typeof switchMyTab === "function") {
    switchMyTab(_myCurrentTab);
    if (typeof loadMyRisks === "function") loadMyRisks(false);
    if (typeof loadMyForecasts === "function") loadMyForecasts();
    if (typeof loadMyHolders === "function") loadMyHolders();
    // K 线 由 loadMyList 之后异步触发
  }

  // 进入「复盘」页时自动加载数据
  if (view === "review" && typeof loadReviewDates === "function") {
    loadReviewDates().then(() => loadReview(_reviewCurrentDate));
  }

  // 进入「筛选」页时加载策略卡片
  if (view === "screener" && typeof loadScreenerStrategies === "function") {
    loadScreenerStrategies();
  }

  // 动画 —— 数据密集页跳过入场 fade
  if (!opts.silent && view !== "my" && view !== "review") {
    const el = document.getElementById("view-" + view);
    if (el) gsap.from(el, { opacity: 0, y: 12, duration: 0.35, ease: "power2.out" });
    gsap.from("#hero-sub", { opacity: 0, y: 8, duration: 0.3, ease: "power2.out" });
  }
}

window.addEventListener("hashchange", () => switchView(getCurrentView()));

// 先把视图状态定好（避免 GSAP 同时作用到隐藏的 view-card 上）
switchView(getCurrentView(), { silent: true });

// ── 首屏入场动画（只动画当前可见的 view-card）──
const _activeView = "#view-" + getCurrentView();
gsap.timeline({ defaults: { ease: "power3.out" } })
  .from(".nav",        { opacity: 0, y: -10, duration: 0.45 })
  .from(".hero-title", { opacity: 0, y: 32, scale: 0.985, filter: "blur(6px)", duration: 0.95 }, "-=0.15")
  .from(".hero-sub",   { opacity: 0, y: 16, duration: 0.65 }, "-=0.6")
  .from(_activeView,   { opacity: 0, y: 28, duration: 0.7 }, "-=0.55");

document.getElementById("add-stock-btn").addEventListener("click", () => {
  const container = document.getElementById("stock-rows");
  const row = createStockRow();
  container.appendChild(row);
  gsap.from(row, { opacity: 0, y: -10, duration: 0.25, ease: "power2.out" });
  row.querySelector(".stock-input").focus();
});

// ── 提交诊断 ──
document.getElementById("diagnose-btn").addEventListener("click", runDiagnosis);
document.getElementById("diagnose-only-btn").addEventListener("click", runDiagnoseOnly);

// 总资金输入：自动千分位格式化
(function setupCapitalFormat() {
  const el = document.getElementById("capital-input");
  if (!el) return;
  el.addEventListener("input", e => {
    const raw = e.target.value.replace(/[^0-9]/g, "");
    e.target.value = raw ? Number(raw).toLocaleString("en-US") : "";
  });
  el.addEventListener("blur", e => {
    const raw = e.target.value.replace(/[^0-9]/g, "");
    e.target.value = raw ? Number(raw).toLocaleString("en-US") : "";
  });
})();

// ─────────────────────────────────────────────
// 输入缓存：localStorage 记住上一轮的输入
// ─────────────────────────────────────────────
const _LS_KEY_ALLOC = "ggi:alloc-inputs";       // {capital, codes:[...]}
const _LS_KEY_DIAG  = "ggi:diag-input";          // {code}

function saveAllocInputs(capital, codes) {
  try {
    localStorage.setItem(_LS_KEY_ALLOC, JSON.stringify({ capital, codes, ts: Date.now() }));
  } catch (e) { /* ignore quota errors */ }
}
function saveDiagInput(code) {
  try {
    localStorage.setItem(_LS_KEY_DIAG, JSON.stringify({ code, ts: Date.now() }));
  } catch (e) {}
}
function loadAllocInputs() {
  try { return JSON.parse(localStorage.getItem(_LS_KEY_ALLOC) || "null"); }
  catch (e) { return null; }
}
function loadDiagInput() {
  try { return JSON.parse(localStorage.getItem(_LS_KEY_DIAG) || "null"); }
  catch (e) { return null; }
}

// 页面加载时回填缓存的输入
(function restoreInputs() {
  // 资产配置页
  const alloc = loadAllocInputs();
  if (alloc) {
    if (alloc.capital) {
      const capEl = document.getElementById("capital-input");
      if (capEl) capEl.value = Number(alloc.capital).toLocaleString("en-US");
    }
    if (alloc.codes && alloc.codes.length) {
      const container = document.getElementById("stock-rows");
      if (container) {
        // 第一只用现有的 row，其它通过 createStockRow 追加
        const firstInput = container.querySelector(".stock-input");
        if (firstInput) firstInput.value = alloc.codes[0] || "";
        for (let i = 1; i < alloc.codes.length; i++) {
          const row = createStockRow(alloc.codes[i]);
          container.appendChild(row);
        }
      }
    }
  }
  // 诊股页（多股，回填到第一个输入框）
  const diag = loadDiagInput();
  if (diag && diag.code) {
    const el = document.querySelector(".diag-stock-input");
    if (el) el.value = diag.code;
  }
})();

async function runDiagnosis() {
  // 千分位字符串 → 数字
  const capitalRaw = document.getElementById("capital-input").value.replace(/[^0-9]/g, "");
  const capital = parseFloat(capitalRaw);
  if (!capital || capital <= 0) {
    alert("请输入有效的总资金金额");
    return;
  }
  const codes = Array.from(
    document.querySelectorAll("#view-allocation .stock-input")
  ).map(el => el.value.trim().toUpperCase()).filter(Boolean);
  if (codes.length === 0) {
    alert("请至少输入一只股票代码");
    return;
  }
  saveAllocInputs(capital, codes);
  await _submitDiagnose(
    { total_capital: capital, stock_codes: codes },
    "diagnose-btn"
  );
}

// 诊股页：添加/删除股票行
const _DIAG_MAX = 5;
function addDiagStockRow() {
  const container = document.getElementById("diag-stock-rows");
  if (container.querySelectorAll(".stock-row").length >= _DIAG_MAX) {
    showToast(`最多 ${_DIAG_MAX} 支并发`, "neutral");
    return;
  }
  const row = document.createElement("div");
  row.className = "stock-row";
  row.innerHTML = `
    <input class="stock-input diag-stock-input" type="text" placeholder="6 位代码" maxlength="6"
      oninput="this.value=this.value.replace(/[^0-9]/g,'')">
    <button class="remove-btn" aria-label="删除" onclick="removeDiagStockRow(this)">−</button>
  `;
  container.appendChild(row);
  if (typeof gsap !== "undefined") {
    gsap.from(row, { opacity: 0, y: -10, duration: 0.25, ease: "power2.out" });
  }
  row.querySelector(".diag-stock-input").focus();
}
function removeDiagStockRow(btn) {
  const rows = document.querySelectorAll("#diag-stock-rows .stock-row");
  if (rows.length <= 1) return;
  const row = btn.closest(".stock-row");
  if (typeof gsap !== "undefined") {
    gsap.to(row, {
      opacity: 0, x: -16, duration: 0.2, ease: "power1.in",
      onComplete: () => row.remove(),
    });
  } else {
    row.remove();
  }
}
document.getElementById("add-diag-stock-btn")?.addEventListener("click", addDiagStockRow);

async function runDiagnoseOnly() {
  // 支持多股：从所有 .diag-stock-input 拿值
  const inputs = document.querySelectorAll(".diag-stock-input");
  const codes = Array.from(inputs)
    .map(i => i.value.trim())
    .filter(c => c.length === 6);
  if (codes.length === 0) {
    showToast("请输入至少 1 支股票代码", "loss");
    return;
  }
  if (codes.length > _DIAG_MAX) {
    showToast(`最多 ${_DIAG_MAX} 支`, "loss");
    return;
  }
  // 去重保序
  const uniqCodes = [...new Set(codes)];
  await _submitDiagnose({ stock_codes: uniqCodes }, "diagnose-only-btn");
  return;

  // 旧单股代码保留以防别处引用
  const code = document.getElementById("single-stock-input")?.value?.trim();
  if (!code || code.length < 6) {
    alert("请输入完整的 6 位股票代码");
    return;
  }
  saveDiagInput(code);
  await _submitDiagnose({ stock_codes: [code] }, "diagnose-only-btn");
}

async function _submitDiagnose(payload, btnId) {
  showLoading(btnId);
  try {
    const resp = await fetch("/api/diagnose", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (!resp.ok) {
      const err = await resp.json().catch(() => ({ detail: "服务器错误" }));
      throw new Error(err.detail || "诊断请求失败");
    }
    const data = await resp.json();
    hideLoading(btnId);
    renderResults(data);
    fetchCommentariesAsync(data.stocks);
  } catch (e) {
    hideLoading(btnId);
    showError(e.message);
  }
}

function showLoading(btnId) {
  if (btnId) document.getElementById(btnId).disabled = true;
  document.getElementById("results-section").style.display = "none";
  const ld = document.getElementById("loading-state");
  ld.style.display = "block";
  gsap.from(ld, { opacity: 0, duration: 0.3 });
}

function hideLoading(btnId) {
  document.getElementById("loading-state").style.display = "none";
  if (btnId) document.getElementById(btnId).disabled = false;
}

function showError(msg) {
  const el = document.getElementById("error-msg");
  el.textContent = "错误：" + msg;
  el.style.display = "block";
  gsap.from(el, { opacity: 0, y: 8, duration: 0.3 });
  setTimeout(() => { el.style.display = "none"; }, 8000);
}

// ─────────────────────────────────────────────
// 渲染结果
// ─────────────────────────────────────────────
function renderResults(data) {
  const section = document.getElementById("results-section");
  section.style.display = "block";
  section.innerHTML = "";

  // Meta banner
  section.appendChild(buildMetaBanner(data));

  // Disclaimer
  const disc = document.createElement("div");
  disc.className = "disclaimer-banner";
  disc.innerHTML = `<span>⚠</span>
    <span>本系统输出为基于公开数据的量化参考，非投资建议，不保证数据准确性与时效，使用者自行承担决策风险。</span>`;
  section.appendChild(disc);

  // Diagnosis cards heading
  const h2 = document.createElement("div");
  h2.className = "section-heading";
  h2.innerHTML = `个股诊断 <span>共 ${data.stock_count} 只 / 通过 ${data.passed_count} / 否决 ${data.vetoed_count}</span>`;
  section.appendChild(h2);

  // Diagnosis grid
  const grid = document.createElement("div");
  grid.className = "diagnosis-grid";
  data.stocks.forEach(s => grid.appendChild(buildDiagnosisCard(s)));
  section.appendChild(grid);

  // Allocation section (仅当传了 total_capital 时才有)
  if (data.allocation) {
    section.appendChild(buildAllocationSection(data));
  }

  // Export bar
  section.appendChild(buildExportBar());

  // 结果出来后直接隐藏背景 orbs + 嵌套 backdrop-filter
  document.body.classList.add("results-shown");

  // 卡片入场：只对整个 grid 做一次 fade，不再 per-card stagger（省 N 个 timeline）
  const gridEl = section.querySelector(".diagnosis-grid");
  if (gridEl) gsap.from(gridEl, { opacity: 0, y: 16, duration: 0.35, ease: "power2.out" });

  // Stars：直接点亮，省掉逐星 fromTo（视觉差几乎无感）
  document.querySelectorAll(".star-display").forEach(display => {
    const targetStars = parseFloat(display.dataset.stars || "0");
    const svgs = display.querySelectorAll(".star-icon");
    svgs.forEach((svg, i) => {
      const shouldFill = i < Math.floor(targetStars) || (i === Math.floor(targetStars) && targetStars % 1 >= 0.5);
      if (shouldFill) svg.classList.add("filled");
    });
  });

  // 数字直接渲染终值，避免 1.2s onUpdate 重写每帧触发 reflow
  document.querySelectorAll("[data-counter]").forEach(el => {
    const v = parseFloat(el.dataset.counter || "0");
    const prefix = el.dataset.prefix || "";
    const suffix = el.dataset.suffix || "";
    const decimals = parseInt(el.dataset.decimals || "1");
    let str;
    if (suffix === "%" && decimals === 2) str = v.toFixed(2);
    else if (decimals === 0) str = Math.round(v).toLocaleString("zh-CN");
    else str = v.toFixed(decimals);
    el.textContent = prefix + str + suffix;
  });

  // 进度条：用 transform scaleX 替代 width 动画（GPU 合成，零 layout）
  document.querySelectorAll(".dim-bar-fill").forEach((bar, idx) => {
    const target = bar.style.width;
    if (!target || target === "0%" || target === "NaN%") return;
    gsap.fromTo(bar,
      { scaleX: 0 },
      { scaleX: 1, duration: 0.55, ease: "power3.out", delay: 0.2 + idx * 0.015 }
    );
  });

  // Scroll to results
  gsap.to(window, { scrollTo: { y: section, offsetY: 80 }, duration: 0.6, ease: "power2.inOut" });
}

// ─────────────────────────────────────────────
// Meta banner
// ─────────────────────────────────────────────
function buildMetaBanner(data) {
  const div = document.createElement("div");
  div.className = "meta-banner";
  div.innerHTML = `
    <div class="meta-left">
      <strong>生成时间：</strong>${data.generated_at} &ensp;
      <strong>数据截至：</strong>${data.data_date} &ensp;
      ${data.total_capital ? `<strong>总资金：</strong>¥${data.total_capital.toLocaleString("zh-CN")}` : ''}
    </div>
    <div class="meta-right">时点快照，数据存在延迟，请以实际行情为准</div>
  `;
  return div;
}

// ─────────────────────────────────────────────
// 诊股完整 K 线（蜡烛 + MA5/10/20 + 成交量副图）
// 数据：/api/diag/kline?code=X&days=120
// 用 lightweight-charts；单图三 priceScale：右(主)、空字符串(成交量 overlay)
// ─────────────────────────────────────────────
const _diagKlineLoaded = new Set();   // 防重渲（同 code 卡片重诊时清掉）

function _computeMA(items, period) {
  const out = [];
  for (let i = period - 1; i < items.length; i++) {
    let sum = 0;
    for (let j = i - period + 1; j <= i; j++) sum += items[j].close;
    out.push({ time: items[i].time, value: sum / period });
  }
  return out;
}

// EMA on a plain values[] array. Returns same-length array with leading nulls.
function _ema(values, period) {
  const out = new Array(values.length).fill(null);
  if (values.length < period) return out;
  let sum = 0;
  for (let i = 0; i < period; i++) sum += values[i];
  out[period - 1] = sum / period;
  const k = 2 / (period + 1);
  for (let i = period; i < values.length; i++) {
    out[i] = values[i] * k + out[i - 1] * (1 - k);
  }
  return out;
}

// RSI(14), Wilder smoothing
function _computeRSI(items, period = 14) {
  const out = [];
  if (items.length <= period) return out;
  let avgGain = 0, avgLoss = 0;
  for (let i = 1; i <= period; i++) {
    const ch = items[i].close - items[i - 1].close;
    if (ch > 0) avgGain += ch; else avgLoss -= ch;
  }
  avgGain /= period; avgLoss /= period;
  const first = avgLoss === 0 ? 100 : 100 - 100 / (1 + avgGain / avgLoss);
  out.push({ time: items[period].time, value: first });
  for (let i = period + 1; i < items.length; i++) {
    const ch = items[i].close - items[i - 1].close;
    const g = ch > 0 ? ch : 0;
    const l = ch < 0 ? -ch : 0;
    avgGain = (avgGain * (period - 1) + g) / period;
    avgLoss = (avgLoss * (period - 1) + l) / period;
    const rsi = avgLoss === 0 ? 100 : 100 - 100 / (1 + avgGain / avgLoss);
    out.push({ time: items[i].time, value: rsi });
  }
  return out;
}

// MACD(12, 26, 9): DIF = EMA12 - EMA26; DEA = EMA(DIF, 9); HIST = (DIF - DEA) * 2
function _computeMACD(items, fast = 12, slow = 26, signal = 9) {
  const closes = items.map(it => it.close);
  const emaFast = _ema(closes, fast);
  const emaSlow = _ema(closes, slow);
  const difFull = closes.map((_, i) =>
    emaFast[i] != null && emaSlow[i] != null ? emaFast[i] - emaSlow[i] : null
  );
  const difStart = difFull.findIndex(v => v != null);
  if (difStart < 0) return { dif: [], dea: [], hist: [] };
  const difCompact = difFull.slice(difStart);
  const deaCompact = _ema(difCompact, signal);

  const dif = [], dea = [], hist = [];
  for (let i = difStart; i < items.length; i++) {
    const d = difFull[i];
    dif.push({ time: items[i].time, value: d });
    const deaVal = deaCompact[i - difStart];
    if (deaVal != null) {
      dea.push({ time: items[i].time, value: deaVal });
      const h = (d - deaVal) * 2;
      hist.push({
        time: items[i].time,
        value: h,
        color: h >= 0 ? "rgba(220, 38, 38, 0.55)" : "rgba(22, 163, 74, 0.55)",
      });
    }
  }
  return { dif, dea, hist };
}

// KDJ(9, 3, 3) — 国内通行口径（SMA 1:2 加权）
function _computeKDJ(items, n = 9) {
  const out = { K: [], D: [], J: [] };
  if (items.length < n) return out;
  let prevK = 50, prevD = 50;
  for (let i = n - 1; i < items.length; i++) {
    let lo = Infinity, hi = -Infinity;
    for (let j = i - n + 1; j <= i; j++) {
      if (items[j].low < lo) lo = items[j].low;
      if (items[j].high > hi) hi = items[j].high;
    }
    const rsv = hi === lo ? 0 : (items[i].close - lo) / (hi - lo) * 100;
    const K = (2 * prevK + rsv) / 3;
    const D = (2 * prevD + K) / 3;
    const J = 3 * K - 2 * D;
    out.K.push({ time: items[i].time, value: K });
    out.D.push({ time: items[i].time, value: D });
    out.J.push({ time: items[i].time, value: J });
    prevK = K; prevD = D;
  }
  return out;
}

// BOLL(20, 2)
function _computeBOLL(items, period = 20, mult = 2) {
  const out = { upper: [], mid: [], lower: [] };
  for (let i = period - 1; i < items.length; i++) {
    let sum = 0;
    for (let j = i - period + 1; j <= i; j++) sum += items[j].close;
    const mid = sum / period;
    let sq = 0;
    for (let j = i - period + 1; j <= i; j++) sq += (items[j].close - mid) ** 2;
    const std = Math.sqrt(sq / period);
    out.upper.push({ time: items[i].time, value: mid + mult * std });
    out.mid.push  ({ time: items[i].time, value: mid });
    out.lower.push({ time: items[i].time, value: mid - mult * std });
  }
  return out;
}

async function loadDiagKline(code) {
  const container = document.getElementById("diag-kline-" + code);
  if (!container) return;
  if (_diagKlineLoaded.has(code)) return;
  _diagKlineLoaded.add(code);
  try {
    const res = await fetch(`/api/diag/kline?code=${encodeURIComponent(code)}&days=120`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    const items = data.items || [];
    if (!items.length) {
      const reason = data.error || "K 线数据不可用（接口超时或被限速）";
      container.innerHTML = `<div class="diag-kline-empty">${fvBadge(reason, "error", "K 线缺失")} <span>${escHtml(reason)}</span></div>`;
      return;
    }
    container.classList.add("loaded");
    container.innerHTML = "";
    _renderDiagKline(container, items);
  } catch (e) {
    const reason = `加载失败：${e.message}`;
    container.innerHTML = `<div class="diag-kline-empty">${fvBadge(reason, "error", "K 线加载失败")} <span>${escHtml(reason)}</span></div>`;
    _diagKlineLoaded.delete(code);   // 允许下次重试
  }
}

function _renderDiagKline(container, items) {
  if (typeof LightweightCharts === "undefined") {
    container.innerHTML = `<div class="diag-kline-empty">图表库未加载</div>`;
    return;
  }
  const chart = LightweightCharts.createChart(container, {
    width: container.clientWidth,
    height: 320,
    layout: { background: { color: "#FFFFFF" }, textColor: "#6B7280", fontSize: 11 },
    grid: {
      vertLines: { color: "#F3F4F6" },
      horzLines: { color: "#F3F4F6" },
    },
    rightPriceScale: {
      borderColor: "#E5E7EB",
      scaleMargins: { top: 0.08, bottom: 0.30 },   // 给底部 30% 留给副图
    },
    timeScale: {
      borderColor: "#E5E7EB",
      rightOffset: 4,
      barSpacing: 6,
    },
    crosshair: { mode: LightweightCharts.CrosshairMode.Magnet },
    handleScroll: { mouseWheel: true, pressedMouseMove: true },
    handleScale:  { axisPressedMouseMove: true, mouseWheel: true, pinch: true },
  });

  // 主 series：蜡烛（A 股惯例：涨红跌绿）
  const candle = chart.addCandlestickSeries({
    upColor:         "#DC2626",
    downColor:       "#16A34A",
    borderUpColor:   "#DC2626",
    borderDownColor: "#16A34A",
    wickUpColor:     "#DC2626",
    wickDownColor:   "#16A34A",
    priceLineVisible: false,
  });
  candle.setData(items);

  // MA5 / MA10 / MA20
  const lineOpts = (color, dashed = false) => ({
    color,
    lineWidth: 1.5,
    lineStyle: dashed ? 2 : 0,   // 0 solid · 2 dashed
    priceLineVisible: false,
    lastValueVisible: false,
    crosshairMarkerVisible: false,
  });
  chart.addLineSeries(lineOpts("#FBBF24")).setData(_computeMA(items, 5));
  chart.addLineSeries(lineOpts("#C084FC")).setData(_computeMA(items, 10));
  chart.addLineSeries(lineOpts("#60A5FA")).setData(_computeMA(items, 20));

  // BOLL(20, 2) 叠主图（淡紫色，上下轨实线 / 中轨虚线，区分于 MA）
  const boll = _computeBOLL(items, 20, 2);
  const BOLL_COLOR = "#A78BFA";
  chart.addLineSeries({ ...lineOpts(BOLL_COLOR), lineWidth: 1 }).setData(boll.upper);
  chart.addLineSeries({ ...lineOpts(BOLL_COLOR, true), lineWidth: 1 }).setData(boll.mid);
  chart.addLineSeries({ ...lineOpts(BOLL_COLOR), lineWidth: 1 }).setData(boll.lower);

  // 副图：默认成交量，可由 tab 切换为 RSI / MACD / KDJ
  // 用独立 priceScaleId 隔离 Y 轴；切换时移除旧 series 再加新
  let subSeries = [];
  const SUB_TOP = 0.78;
  function clearSub() {
    subSeries.forEach(s => { try { chart.removeSeries(s); } catch (_) {} });
    subSeries = [];
  }
  function setIndicator(type) {
    clearSub();
    if (type === "volume") {
      const vol = chart.addHistogramSeries({
        priceFormat: { type: "volume" },
        priceScaleId: "sub",
      });
      vol.setData(items.map(it => ({
        time:  it.time,
        value: it.volume || 0,
        color: it.close >= it.open
          ? "rgba(220, 38, 38, 0.40)"
          : "rgba(22, 163, 74, 0.40)",
      })));
      subSeries.push(vol);
    } else if (type === "rsi") {
      const rsi = _computeRSI(items, 14);
      const s = chart.addLineSeries({
        color: "#7C3AED", lineWidth: 1.5,
        priceScaleId: "sub",
        priceLineVisible: false, lastValueVisible: false,
      });
      s.setData(rsi);
      // 70 / 30 参考线
      const ref = (val, color) => {
        const r = chart.addLineSeries({
          color, lineWidth: 1, lineStyle: 2,
          priceScaleId: "sub",
          priceLineVisible: false, lastValueVisible: false,
          crosshairMarkerVisible: false,
        });
        r.setData(rsi.map(p => ({ time: p.time, value: val })));
        subSeries.push(r);
      };
      ref(70, "rgba(220, 38, 38, 0.30)");
      ref(30, "rgba(37, 99, 235, 0.30)");
      subSeries.push(s);
    } else if (type === "macd") {
      const m = _computeMACD(items, 12, 26, 9);
      const hist = chart.addHistogramSeries({
        priceScaleId: "sub",
        priceLineVisible: false, lastValueVisible: false,
      });
      hist.setData(m.hist);
      const dif = chart.addLineSeries({
        color: "#FBBF24", lineWidth: 1.5,
        priceScaleId: "sub",
        priceLineVisible: false, lastValueVisible: false,
      });
      dif.setData(m.dif);
      const dea = chart.addLineSeries({
        color: "#60A5FA", lineWidth: 1.5,
        priceScaleId: "sub",
        priceLineVisible: false, lastValueVisible: false,
      });
      dea.setData(m.dea);
      subSeries.push(hist, dif, dea);
    } else if (type === "kdj") {
      const k = _computeKDJ(items, 9);
      const kS = chart.addLineSeries({ color: "#FBBF24", lineWidth: 1.5, priceScaleId: "sub", priceLineVisible: false, lastValueVisible: false });
      kS.setData(k.K);
      const dS = chart.addLineSeries({ color: "#60A5FA", lineWidth: 1.5, priceScaleId: "sub", priceLineVisible: false, lastValueVisible: false });
      dS.setData(k.D);
      const jS = chart.addLineSeries({ color: "#EC4899", lineWidth: 1.5, priceScaleId: "sub", priceLineVisible: false, lastValueVisible: false });
      jS.setData(k.J);
      subSeries.push(kS, dS, jS);
    }
    chart.priceScale("sub").applyOptions({ scaleMargins: { top: SUB_TOP, bottom: 0 } });
  }
  setIndicator("volume");

  // tab 切换：从 K 线容器外的 .indicator-tabs 委托
  const tabsEl = container.parentElement?.querySelector(".indicator-tabs");
  if (tabsEl) {
    tabsEl.addEventListener("click", e => {
      const btn = e.target.closest("[data-indicator]");
      if (!btn) return;
      tabsEl.querySelectorAll(".indicator-tab").forEach(b => b.classList.remove("active"));
      btn.classList.add("active");
      setIndicator(btn.dataset.indicator);
    });
  }

  chart.timeScale().fitContent();

  // 响应宽度
  if (typeof ResizeObserver !== "undefined") {
    const ro = new ResizeObserver(entries => {
      for (const e of entries) {
        chart.applyOptions({ width: Math.max(200, e.contentRect.width) });
      }
    });
    ro.observe(container);
  }
}


// ─────────────────────────────────────────────
// 诊断卡片
// ─────────────────────────────────────────────
function buildDiagnosisCard(s) {
  const card = document.createElement("div");
  card.className = "diagnosis-card";
  card.dataset.code = s.code;

  // Header
  const hdr = document.createElement("div");
  hdr.className = "card-header";

  // Left: title + badges
  const left = document.createElement("div");
  let badge = "";
  if (s.vetoed)
    badge = `<span class="status-badge badge-veto">已否决</span>`;
  else if (s.low_score_warning)
    badge = `<span class="status-badge badge-warn">建议下调</span>`;
  else
    badge = `<span class="status-badge badge-pass">通过</span>`;

  const priceStr = s.price ? `¥${s.price.toFixed(2)}` : "价格不可用";
  // 名称为代码时直接显示代码（不再标"待更新"）
  const nameDisplay = escHtml(s.name || s.code);
  // 检查是否有获取失败的字段（state 是否完整）
  const hasFailures = hasAnyDataFailure(s);
  const refetchBtn = hasFailures
    ? `<button class="card-refetch-btn" title="单独重诊此股（数据源 EM 偶尔限速，可隔几分钟重试）"
              onclick="refetchStock('${s.code}', this)">↻ 重试此股</button>`
    : "";

  // 产业链位置 + 行业归属
  let industryBadge = "";
  const ind = s.industry;
  if (ind && ind.chain_position && ind.chain_position !== "unknown") {
    const chainColors = {
      upstream:   { bg: "rgba(225,29,72,.10)",  fg: "var(--up)",  label: "上游" },
      midstream:  { bg: "rgba(234,88,12,.10)",  fg: "var(--accent)", label: "中游" },
      downstream: { bg: "rgba(37,99,235,.10)",  fg: "var(--down)", label: "下游" },
    };
    const c = chainColors[ind.chain_position];
    const indName = ind.industry ? ind.industry.split("-").slice(-1)[0] : "";
    industryBadge = `<span class="industry-badge" style="background:${c.bg};color:${c.fg}" title="${escHtml(ind.industry || '')}">⛓ ${c.label}${indName ? ' · ' + escHtml(indName) : ''}</span>`;
  } else if (ind && ind.industry) {
    industryBadge = `<span class="industry-badge industry-unknown" title="${escHtml(ind.industry)}">⛓ ${escHtml(ind.industry.split("-").slice(-1)[0])}</span>`;
  }

  // 研报覆盖度 + 一致目标价对比（Serenity 方法论的证据强度维度）
  // 无数据时也显示占位，让用户知道"已尝试但无数据"而非"功能没生效"
  let researchStr = "";
  const rating = s.rating;
  if (rating && rating.target_avg && s.price) {
    const upside = ((rating.target_avg - s.price) / s.price * 100).toFixed(1);
    const sign = upside >= 0 ? "+" : "";
    const color = upside >= 0 ? "var(--up)" : "var(--down)";
    const consensus = rating.consensus || {};
    const totalCov = (consensus.bullish || 0) + (consensus.neutral || 0) + (consensus.bearish || 0);
    researchStr = `&ensp;<span style="font-size:12px;color:var(--text-3)">研报覆盖 <strong style="color:var(--text-1)">${totalCov}</strong> 家</span>` +
                  `&ensp;<span style="font-size:12px;color:var(--text-3)">一致目标价 <strong style="color:var(--text-1)">¥${rating.target_avg.toFixed(2)}</strong></span>` +
                  `&ensp;<span style="font-size:12px;color:${color};font-weight:600">上行空间 ${sign}${upside}%</span>`;
  } else if (rating && rating.consensus) {
    const c = rating.consensus;
    const totalCov = (c.bullish || 0) + (c.neutral || 0) + (c.bearish || 0);
    if (totalCov > 0) {
      researchStr = `&ensp;<span style="font-size:12px;color:var(--text-3)">研报覆盖 <strong style="color:var(--text-1)">${totalCov}</strong> 家（无目标价）</span>`;
    } else {
      researchStr = `&ensp;<span style="font-size:12px;color:var(--text-5)">研报暂无覆盖</span>`;
    }
  } else if (rating) {
    const err = rating.error || "近 30 天内未检索到机构研报";
    const level = rating.error ? "error" : "info";
    researchStr = `&ensp;${fvBadge(err, level, "研报")}`;
  }

  left.innerHTML = `
    <div class="card-title-row">
      <span class="stock-name">${nameDisplay}</span>
      <span class="stock-code">${s.code}</span>
      ${marketBadgeHtml(s.code)}
      ${badge}
      ${industryBadge}
      ${refetchBtn}
    </div>
    <div style="margin-top:4px;font-size:13px;color:var(--text-3)">
      当前价格：<strong style="color:var(--text-1)">${priceStr}</strong>
      ${s.price_date ? `&ensp;(${s.price_date})` : ""}
      ${s.circ_cap ? `&ensp;流通市值：${(s.circ_cap/1e8).toFixed(1)}亿` : ""}
      ${researchStr}
    </div>
  `;

  // Right: composite score
  const right = document.createElement("div");
  right.className = "composite-score-box";
  const stars = s.composite_stars || 0;
  right.innerHTML = `
    <div class="composite-stars-row">
      <div class="star-display" data-stars="${stars}">${buildStarSVGs(5)}</div>
    </div>
    <div class="composite-num" data-counter="${stars}" data-suffix="★" data-decimals="1">0★</div>
    <div class="composite-label">综合评级</div>
  `;

  hdr.appendChild(left);
  hdr.appendChild(right);
  card.appendChild(hdr);

  // 完整 K 线（蜡烛 + MA5/10/20 + 成交量副图）— 异步加载
  const klineBox = document.createElement("div");
  klineBox.className = "diag-kline-box";
  klineBox.dataset.code = s.code;
  klineBox.innerHTML = `
    <div class="diag-kline-header">
      <span class="diag-kline-title">日 K 线（近 120 日，前复权）</span>
      <span class="diag-kline-legend">
        <span class="ma-tag ma5">MA5</span>
        <span class="ma-tag ma10">MA10</span>
        <span class="ma-tag ma20">MA20</span>
        <span class="ma-tag boll">BOLL(20,2)</span>
      </span>
    </div>
    <div class="diag-kline-chart" id="diag-kline-${s.code}"></div>
    <div class="indicator-tabs" role="tablist" aria-label="副图指标">
      <button class="indicator-tab active" data-indicator="volume" role="tab">成交量</button>
      <button class="indicator-tab"        data-indicator="rsi"    role="tab" title="RSI(14)，> 70 超买 / < 30 超卖">RSI(14)</button>
      <button class="indicator-tab"        data-indicator="macd"   role="tab" title="MACD(12,26,9)，DIF 上穿 DEA 为金叉">MACD</button>
      <button class="indicator-tab"        data-indicator="kdj"    role="tab" title="KDJ(9,3,3)，J > 100 超买 / J < 0 超卖">KDJ</button>
    </div>
  `;
  card.appendChild(klineBox);
  // 卡片 append 到 DOM 之后再触发渲染
  setTimeout(() => loadDiagKline(s.code), 0);

  // Veto info
  if (s.vetoed && s.veto_reason) {
    const vp = document.createElement("p");
    vp.style.cssText = "color:var(--down);font-size:13px;margin-bottom:14px;padding:8px 12px;background:var(--fail-bg);border-radius:6px;";
    vp.textContent = "否决原因：" + s.veto_reason;
    card.appendChild(vp);
  }

  // Fetch error
  if (s.fetch_error) {
    const ep = document.createElement("div");
    ep.className = "fetch-error-banner";
    ep.innerHTML = `${fvBadge(s.fetch_error, "error", "数据获取失败")}
      <span class="fetch-error-msg">${escHtml(s.fetch_error)}</span>`;
    card.appendChild(ep);
  }

  // Dimensions list
  const dimList = document.createElement("div");
  dimList.className = "dimensions-list";

  for (const [key, label] of Object.entries(DIM_LABELS)) {
    const dim = (s.dimensions || {})[key];
    if (!dim) continue;
    dimList.appendChild(buildDimRow(key, label, dim));
  }
  card.appendChild(dimList);

  // AI Commentary（始终显示，内容由异步请求填入）
  const box = document.createElement("div");
  box.className = "commentary-box";
  box.id = "commentary-box-" + s.code;
  box.innerHTML = `
    <div class="commentary-header">AI 点评</div>
    <div class="commentary-loading" style="display:flex;align-items:center;gap:8px;color:var(--text-4);font-size:13px">
      <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"
        style="animation:spin .8s linear infinite">
        <path d="M12 2v4M12 18v4M4.93 4.93l2.83 2.83M16.24 16.24l2.83 2.83M2 12h4M18 12h4M4.93 19.07l2.83-2.83M16.24 7.76l2.83-2.83"/>
      </svg>
      正在生成 AI 点评...
    </div>
    <div class="commentary-text" style="display:none"></div>
    <div class="commentary-disclaimer">以上为基于公开数据的量化参考，非投资建议，不保证数据准确性与时效，使用者自行承担决策风险。</div>
  `;
  // 加载完成后显示文字
  const observer = new MutationObserver(() => {
    const textEl = box.querySelector(".commentary-text");
    if (textEl && textEl.textContent) textEl.style.display = "block";
  });
  observer.observe(box.querySelector(".commentary-text"), { childList: true, characterData: true, subtree: true });
  card.appendChild(box);

  // 个股仓位信号（综合判断 → 乘子）
  const sig = s.signal;
  if (sig && sig.reasons && sig.reasons.length) {
    const signalEl = document.createElement("div");
    signalEl.className = "stock-signal-panel";
    const mult = sig.multiplier || 1.0;
    const multClass = mult >= 1.15 ? "mult-up"
                     : mult <= 0.85 ? "mult-down"
                     : "mult-neutral";
    const multText = mult === 0 ? "0%（不持有）"
                                 : `×${mult.toFixed(2)}（仓位${mult > 1 ? "加成" : mult < 1 ? "减成" : "中性"}）`;
    signalEl.innerHTML = `
      <div class="signal-h">
        <span class="signal-label">仓位信号</span>
        <span class="signal-mult ${multClass}">${multText}</span>
      </div>
      <ul class="signal-reasons">
        ${sig.reasons.map(r => `<li>${escHtml(r)}</li>`).join("")}
      </ul>
    `;
    card.appendChild(signalEl);
  }

  // 催化剂事件紧凑区（两种模式都显示）
  // 无数据/出错时也显示占位行，告知用户接口已尝试
  if (s.catalysts && s.catalysts.items && s.catalysts.items.length) {
    card.appendChild(buildCatalystsCompact(s.catalysts));
  } else if (s.catalysts) {
    const empty = document.createElement("div");
    empty.className = "catalysts-compact";
    const hasErr = !!s.catalysts.error;
    const reason = s.catalysts.error || "近 30 天内未检索到公告";
    const right = hasErr
      ? fvBadge(reason, "error", "公告失败")
      : `<span class="catalysts-count" style="color:var(--text-5)">${escHtml(reason)}</span>`;
    empty.innerHTML = `
      <div class="catalysts-h">
        <span class="catalysts-label">近 30 天催化剂</span>
        ${right}
      </div>`;
    card.appendChild(empty);
  }

  return card;
}

// 卡片下方的催化剂紧凑面板：类别 pill + 最近 3 条事件
function buildCatalystsCompact(catalysts) {
  const CAT_LABEL = {
    earnings:    { label: "财报",   cls: "cat-earnings" },
    shareholding:{ label: "增减持", cls: "cat-shareholding" },
    operations:  { label: "经营",   cls: "cat-operations" },
    personnel:   { label: "高管",   cls: "cat-personnel" },
    dividend:    { label: "分红",   cls: "cat-dividend" },
    warning:     { label: "风险",   cls: "cat-warning" },
    other:       { label: "其他",   cls: "cat-other" },
  };
  const counts = catalysts.counts || {};
  const items = catalysts.items || [];
  // 优先展示 warning/earnings/operations/shareholding，过滤掉只是高管变动的"噪声"
  const priority = ["warning", "earnings", "operations", "shareholding", "dividend", "personnel", "other"];
  const sortedItems = [...items].sort((a, b) =>
    priority.indexOf(a.category) - priority.indexOf(b.category)
  ).slice(0, 4);

  const wrap = document.createElement("div");
  wrap.className = "catalysts-compact";
  const pillsHtml = priority
    .filter(c => counts[c])
    .map(c => {
      const m = CAT_LABEL[c];
      return `<span class="cat-pill ${m.cls}">${m.label} ${counts[c]}</span>`;
    }).join("");
  wrap.innerHTML = `
    <div class="catalysts-h">
      <span class="catalysts-label">近 30 天催化剂</span>
      <span class="catalysts-count">${items.length} 条</span>
    </div>
    <div class="cat-pills">${pillsHtml}</div>
    <ul class="cat-list-compact">${sortedItems.map(it => {
      const m = CAT_LABEL[it.category] || CAT_LABEL.other;
      return `<li>
        <span class="cat-date">${escHtml(it.date)}</span>
        <span class="cat-tag ${m.cls}">${m.label}</span>
        <span class="cat-title">${escHtml(it.title)}</span>
      </li>`;
    }).join("")}</ul>
  `;
  return wrap;
}

function buildDimRow(key, label, dim) {
  const veto = dim.veto || false;
  const stars = dim.stars || 0;
  const barPct = (stars / 5 * 100).toFixed(0);
  // 颜色规则（A 股惯例：红=好，蓝=否决/差，紫=中性）
  const barColor = veto ? "var(--down)"
                 : (stars >= 4   ? "var(--up)"
                 : (stars >= 2.5 ? "var(--accent)"
                                 : "var(--down)"));

  // 折叠状态下也能看到失败信号：维度本身有 errors 时，名称右侧挂徽章
  const dimErrs = (dim.errors || []).filter(Boolean);
  const validDetails = (dim.details || []).filter(d => d && d.status !== "na");
  const errBadge = dimErrs.length && validDetails.length === 0
    ? `&ensp;${fvBadge(dimErrs.join(" / "), "error", `${dimErrs.length} 项失败`)}`
    : (dimErrs.length
      ? `&ensp;${fvBadge(dimErrs.join(" / "), "warn", `${dimErrs.length} 项缺失`)}`
      : "");

  const wrapper = document.createElement("div");

  const row = document.createElement("div");
  row.className = "dim-row";
  row.innerHTML = `
    <span class="dim-name-cell">${label}${errBadge}</span>
    <div class="dim-bar-wrap">
      <div class="dim-bar-bg">
        <div class="dim-bar-fill" style="width:${barPct}%;background:${barColor}"></div>
      </div>
    </div>
    <span class="dim-stars-cell">${veto ? '<span style="color:var(--down)">否决</span>' : "★".repeat(Math.floor(stars)) + (stars % 1 >= 0.5 ? "½" : "") + "☆".repeat(5 - Math.ceil(stars))}</span>
    <button class="dim-expand-btn" aria-label="展开详情">展开</button>
  `;

  const detail = document.createElement("div");
  detail.className = "dim-detail";
  detail.style.display = "none";
  detail.innerHTML = buildDetailTable(dim);

  row.querySelector(".dim-expand-btn").addEventListener("click", (e) => {
    e.stopPropagation();
    const btn = e.currentTarget;
    const isOpen = detail.style.display !== "none";
    if (isOpen) {
      gsap.to(detail, { opacity: 0, height: 0, duration: 0.2, ease: "power1.in",
        onComplete: () => { detail.style.display = "none"; }
      });
      btn.textContent = "展开";
    } else {
      // 清掉上次收起留下的 inline opacity/height（否则 gsap.from 会从 0 到 0 变空白）
      gsap.set(detail, { clearProps: "opacity,height" });
      detail.style.display = "block";
      detail.style.overflow = "hidden";
      gsap.fromTo(detail,
        { opacity: 0, height: 0 },
        { opacity: 1, height: "auto", duration: 0.25, ease: "power2.out",
          onComplete: () => {
            detail.style.overflow = "";
            gsap.set(detail, { clearProps: "height" });   // 让内容回到 auto 高度
          }
        }
      );
      btn.textContent = "收起";
    }
  });

  row.style.cursor = "default";
  wrapper.appendChild(row);
  wrapper.appendChild(detail);
  return wrapper;
}

function buildDetailTable(dim) {
  const now = Date.now();
  const fmtDateCell = (raw) => {
    if (!raw) return '<span style="color:var(--text-5)">—</span>';
    // 解析日期：支持 YYYY-MM-DD / YYYYMMDD / YYYY-MM
    const s = String(raw).trim();
    const m = s.match(/^(\d{4})[-/]?(\d{2})[-/]?(\d{0,2})/);
    if (!m) return escHtml(s);
    const [, y, mo, d] = m;
    const dateStr = d ? `${y}-${mo}-${d}` : `${y}-${mo}`;
    const ts = Date.parse(`${y}-${mo}-${d || "01"}`);
    if (isNaN(ts)) return dateStr;
    const ageDays = (now - ts) / 86400000;
    if (ageDays > 365) {
      return `<span style="color:var(--down);font-weight:600" title="距今 ${Math.round(ageDays)} 天">${dateStr} ⚠</span>`;
    }
    if (ageDays > 180) {
      return `<span style="color:var(--warn)" title="距今 ${Math.round(ageDays)} 天">${dateStr}</span>`;
    }
    return dateStr;
  };

  // 证据等级徽章：strong=硬数据（财报/官方），medium=统计/技术，weak=软信号
  const EV_BADGE = {
    strong: '<span class="ev-badge ev-strong" title="财报/官方数据，可信度最高">硬</span>',
    medium: '<span class="ev-badge ev-medium" title="技术指标/统计数据">中</span>',
    weak:   '<span class="ev-badge ev-weak" title="资金流/龙虎榜等软信号，可能噪声大">弱</span>',
  };

  const rows = (dim.details || []).map(d => {
    const ptsCls = d.points > 0 ? "pts-good" : d.points < 0 ? "pts-fail" : "pts-na";
    const ptsStr = d.points !== 0 ? (d.points > 0 ? "+" : "") + d.points.toFixed(2) : "±0";
    const dotCls = { good: "dot-good", warn: "dot-warn", fail: "dot-fail", neutral: "dot-neutral", na: "dot-na" }[d.status] || "dot-na";
    const evBadge = EV_BADGE[d.evidence] || EV_BADGE.medium;
    return `<tr>
      <td>${evBadge}${escHtml(d.metric)}</td>
      <td>${escHtml(String(d.value || "N/A"))}</td>
      <td style="color:var(--text-3)">${escHtml(d.threshold || "")}</td>
      <td class="${ptsCls}">${ptsStr}</td>
      <td><span class="status-dot ${dotCls}"></span>${d.status}</td>
      <td style="color:var(--text-4);font-size:11px">${fmtDateCell(d.date)}</td>
    </tr>`;
  }).join("");

  const errRows = (dim.errors || []).map(e =>
    `<tr><td colspan="6" class="err-row">${fvBadge(e, "error", "失败")} <span style="color:var(--text-3)">${escHtml(e)}</span></td></tr>`
  ).join("");

  return `<table class="detail-table">
    <thead><tr>
      <th>指标</th><th>数值</th><th>评分标准</th>
      <th>得分调整</th><th>状态</th><th>数据日期</th>
    </tr></thead>
    <tbody>${rows}${errRows}</tbody>
  </table>`;
}

// ─────────────────────────────────────────────
// 仓位分配区域
// ─────────────────────────────────────────────
// 大盘信号 banner（资产配置专属）
function buildMarketBanner(market) {
  if (!market) return null;
  const div = document.createElement("div");
  div.className = "market-banner";

  const pePct = market.pe_pct;
  // 给 PE 分位画一个温度计
  let temp = "neutral";
  if (pePct !== null && pePct !== undefined) {
    if (pePct < 30)      temp = "cold";
    else if (pePct < 50) temp = "cool";
    else if (pePct < 70) temp = "neutral";
    else if (pePct < 85) temp = "warm";
    else                  temp = "hot";
  }
  const coefPct = Math.round((market.coef || 0) * 100);

  div.innerHTML = `
    <div class="market-banner-h">🌡 今日市场判断 · ${escHtml(market.data_date || "")}</div>
    <div class="market-banner-body">
      <div class="market-metric">
        <span class="market-label">沪深300 PE</span>
        <span class="market-value">${market.pe_current !== null ? market.pe_current.toFixed(2) : "—"}</span>
        <span class="market-sub temp-${temp}">历史分位 ${pePct !== null && pePct !== undefined ? pePct + "%" : "—"}</span>
      </div>
      <div class="market-metric">
        <span class="market-label">上证 RSI(14)</span>
        <span class="market-value">${market.rsi !== null && market.rsi !== undefined ? market.rsi : "—"}</span>
        <span class="market-sub">${market.rsi_adj > 0 ? "超卖+10%" : market.rsi_adj < 0 ? "超买-10%" : "中性"}</span>
      </div>
      <div class="market-metric">
        <span class="market-label">建议总仓系数</span>
        <span class="market-value market-coef temp-${temp}">${coefPct}%</span>
        <span class="market-sub">即 ${100 - coefPct}% 留作机动现金</span>
      </div>
    </div>
    <div class="market-verdict">📊 ${escHtml(market.verdict || "")}</div>
  `;
  return div;
}

function buildAllocationSection(data) {
  const schemes = data.allocation.schemes;
  const section = document.createElement("div");
  section.className = "allocation-section";

  // 大盘信号 banner（在标题之前）
  const market = (data.allocation && data.allocation.market) || null;
  window._lastMarket = market;   // 供 scheme panel 的"计算方法"块取用
  const banner = buildMarketBanner(market);
  if (banner) section.appendChild(banner);

  const h2 = document.createElement("div");
  h2.className = "section-heading";
  h2.innerHTML = `仓位分配方案 <span>三套并行 · 已综合大盘+个股+研究深度三层信号</span>`;
  section.appendChild(h2);

  // Tabs
  const tabs = document.createElement("div");
  tabs.className = "scheme-tabs";
  const schemeKeys = ["equal", "risk_weighted", "score_weighted"];
  const schemeNames = { equal: "等权重", risk_weighted: "风险加权", score_weighted: "评分加权" };
  schemeKeys.forEach((key, i) => {
    const btn = document.createElement("button");
    btn.className = "scheme-tab" + (i === 0 ? " active" : "");
    btn.dataset.target = "panel-" + key;
    btn.textContent = schemeNames[key];
    btn.addEventListener("click", () => switchTab(btn, tabs, section));
    tabs.appendChild(btn);
  });
  section.appendChild(tabs);

  // Panels
  schemeKeys.forEach((key, i) => {
    const scheme = schemes[key];
    if (!scheme) return;
    const panel = document.createElement("div");
    panel.className = "scheme-panel" + (i === 0 ? " active" : "");
    panel.id = "panel-" + key;
    panel.appendChild(buildSchemePanel(scheme));
    section.appendChild(panel);
  });

  return section;
}

function switchTab(clickedBtn, tabsContainer, sectionEl) {
  const allTabs   = tabsContainer.querySelectorAll(".scheme-tab");
  const allPanels = sectionEl.querySelectorAll(".scheme-panel");

  const targetId = clickedBtn.dataset.target;
  const targetPanel = document.getElementById(targetId);
  const activePanel = sectionEl.querySelector(".scheme-panel.active");

  if (activePanel === targetPanel) return;

  // Animate out current
  gsap.to(activePanel, {
    opacity: 0, x: -16, duration: 0.18, ease: "power1.in",
    onComplete: () => {
      activePanel.classList.remove("active");
      allTabs.forEach(t => t.classList.remove("active"));
      clickedBtn.classList.add("active");

      targetPanel.classList.add("active");
      gsap.fromTo(targetPanel,
        { opacity: 0, x: 16 },
        { opacity: 1, x: 0, duration: 0.25, ease: "power2.out" }
      );

      // Re-animate numbers in new panel
      targetPanel.querySelectorAll("[data-counter]").forEach(el => {
        animateNumber(el, 0, parseFloat(el.dataset.counter || "0"),
          el.dataset.prefix || "", el.dataset.suffix || "",
          parseInt(el.dataset.decimals || "0"), 0);
      });
    }
  });
}

function buildSchemePanel(scheme) {
  const wrap = document.createElement("div");

  // Description row
  const desc = document.createElement("div");
  desc.className = "scheme-desc-row";
  desc.innerHTML = `
    <div class="scheme-desc-item">
      <strong>逻辑</strong>${escHtml(scheme.description)}
    </div>
    <div class="scheme-desc-item">
      <strong>适用场景</strong>${escHtml(scheme.applicable)}
    </div>
  `;
  wrap.appendChild(desc);

  // 三档说明
  const depthHint = document.createElement("div");
  depthHint.className = "depth-hint";
  depthHint.innerHTML = `
    💡 <strong>三档为单股仓位上限</strong>：浅 = 听说过；中 = 看过财报；深 = 自己拆过产业链。
    按你对每只股的把握程度对照金额下单，剩余即机动现金。
  `;
  wrap.appendChild(depthHint);

  // 三档数据：优先用 by_depth，没有就用 buy_list 当 medium
  const byDepth = scheme.by_depth || {
    medium: { buy_list: scheme.buy_list, summary: scheme.summary }
  };

  const depths = ["shallow", "medium", "deep"];
  const depthLabels = { shallow: "浅(≤10%)", medium: "中(≤20%)", deep: "深(≤30%)" };

  // 以 medium 档为基准列出所有股票
  const baseList = (byDepth.medium && byDepth.medium.buy_list) || scheme.buy_list || [];

  // 索引每档每股的数据
  const indexByDepth = {};
  depths.forEach(d => {
    indexByDepth[d] = {};
    const bl = byDepth[d] && byDepth[d].buy_list;
    if (bl) bl.forEach(r => { indexByDepth[d][r.code] = r; });
  });

  // 单元格渲染：3 行小字（目标 / 股数 / 实际花费）
  const fmtCell = (r) => {
    if (!r || (!r.shares && !r.target_amount)) {
      return `<span class="note-text">-</span>`;
    }
    const tgt = `¥${(r.target_amount || 0).toLocaleString("zh-CN",{maximumFractionDigits:0})}`;
    const shares = r.shares > 0 ? `${r.shares.toLocaleString("zh-CN")} 股` : "-";
    const total = r.total_cost > 0
      ? `¥${(r.total_cost || 0).toLocaleString("zh-CN",{maximumFractionDigits:0})}`
      : "-";
    return `
      <div class="depth-cell-amt"><span class="depth-cell-label">目标</span>${tgt}</div>
      <div class="depth-cell-sub"><span class="depth-cell-label">股数</span>${shares}</div>
      <div class="depth-cell-sub"><span class="depth-cell-label">花费</span>${total}</div>
    `;
  };

  const rows = baseList.map(r => {
    const isVetoed = !r.weight && r.note;
    const vetoCls  = isVetoed ? "vetoed-row" : "";
    const note = r.note
      ? `<span class="${isVetoed ? "vetoed-note" : "note-text"}">${escHtml(r.note)}</span>`
      : "";

    return `<tr class="${vetoCls}">
      <td>
        <strong>${escHtml(r.name)}</strong><br>
        <span style="font-size:11px;color:var(--text-3);font-family:monospace">${r.code}</span>
      </td>
      <td class="depth-col depth-shallow">${fmtCell(indexByDepth.shallow[r.code])}</td>
      <td class="depth-col depth-medium">${fmtCell(indexByDepth.medium[r.code])}</td>
      <td class="depth-col depth-deep">${fmtCell(indexByDepth.deep[r.code])}</td>
      <td>${note}</td>
    </tr>`;
  }).join("");

  // 汇总行：每档分别汇总
  const sumCell = (depth) => {
    const s = byDepth[depth] && byDepth[depth].summary;
    if (!s) return "-";
    return `
      <div class="depth-cell-amt"><span class="depth-cell-label">投入</span>¥${(s.total_invested||0).toLocaleString("zh-CN",{maximumFractionDigits:0})}</div>
      <div class="depth-cell-sub"><span class="depth-cell-label">费用</span>¥${(s.total_fees||0).toLocaleString("zh-CN",{maximumFractionDigits:0})}</div>
      <div class="depth-cell-sub"><span class="depth-cell-label">剩余</span>¥${(s.remaining_cash||0).toLocaleString("zh-CN",{maximumFractionDigits:0})}</div>
    `;
  };

  const tableWrap = document.createElement("div");
  tableWrap.className = "alloc-table-wrap";
  tableWrap.innerHTML = `<table class="alloc-table alloc-table-depth">
    <thead><tr>
      <th>股票</th>
      <th class="depth-col">${depthLabels.shallow}</th>
      <th class="depth-col">${depthLabels.medium}</th>
      <th class="depth-col">${depthLabels.deep}</th>
      <th>备注</th>
    </tr></thead>
    <tbody>${rows}</tbody>
    <tfoot>
      <tr class="summary-row">
        <td>汇总</td>
        <td class="depth-col">${sumCell("shallow")}</td>
        <td class="depth-col">${sumCell("medium")}</td>
        <td class="depth-col">${sumCell("deep")}</td>
        <td></td>
      </tr>
    </tfoot>
  </table>`;
  wrap.appendChild(tableWrap);

  // 计算方法说明（基于实际市场数据动态生成）
  wrap.appendChild(buildAllocFormula(scheme));
  return wrap;
}

// 表格下方的"计算方法"说明
function buildAllocFormula(scheme) {
  // 试从全局拿大盘信号
  const market = (window._lastMarket) || null;
  const coef = market && typeof market.coef === "number" ? market.coef : null;
  const coefPct = coef !== null ? Math.round(coef * 100) : null;
  const pePct = market && market.pe_pct;
  const verdict = market && market.verdict;

  const div = document.createElement("div");
  div.className = "alloc-formula";

  const lines = [];
  lines.push(`<div class="formula-h">📐 计算方法</div>`);
  lines.push(`
    <div class="formula-row">
      <span class="formula-step">①</span>
      <span class="formula-text">基础权重（${escHtml(scheme.name)} 方案分配）</span>
    </div>`);
  lines.push(`
    <div class="formula-row">
      <span class="formula-step">②</span>
      <span class="formula-text"><strong>× 个股信号乘子</strong>（参见每只股下方的"仓位信号"，越大权重越高）</span>
    </div>`);
  lines.push(`
    <div class="formula-row">
      <span class="formula-step">③</span>
      <span class="formula-text">归一化后 <strong>× 大盘系数 ${coefPct !== null ? coefPct + "%" : "—"}</strong>
      ${pePct !== undefined && pePct !== null ? `（沪深 300 PE 分位 ${pePct}%）` : ""}
      → 总仓位上限</span>
    </div>`);
  lines.push(`
    <div class="formula-row">
      <span class="formula-step">④</span>
      <span class="formula-text"><strong>单股 ≤ 深度档 cap</strong>（浅 10% / 中 20% / 深 30%），超出部分自动转为机动现金</span>
    </div>`);
  lines.push(`
    <div class="formula-tip">
      💡 表内的"机动现金"= 总资金 − 各档实际花费。即使你选「深档」，实际仓位也会被大盘系数封顶。
      ${verdict ? `<br><strong>当前判断：</strong>${escHtml(verdict)}` : ""}
    </div>`);

  div.innerHTML = lines.join("");
  return div;
}

// ─────────────────────────────────────────────
// 导出按钮栏
// ─────────────────────────────────────────────
function buildExportBar() {
  const bar = document.createElement("div");
  bar.innerHTML = `
    <div style="margin-top:8px">
      <div class="section-heading">导出报告</div>
      <div class="export-bar">
        <button class="export-btn" onclick="exportReport('html')">导出 HTML</button>
        <button class="export-btn" onclick="exportReport('excel')">导出 Excel</button>
        <button class="export-btn" onclick="exportReport('pdf')">导出 PDF</button>
        <button class="export-btn" onclick="createShareLink()" style="border-color:#EA580C;color:#EA580C">生成分享链接</button>
        <span class="export-label">分享链接自动隐去所有金额，仅保留代码 / 评分 / 权重 / 点评</span>
      </div>
    </div>
  `;
  return bar;
}

async function createShareLink() {
  try {
    const res = await fetch("/api/share", { method: "POST" });
    if (!res.ok) {
      const d = await res.json().catch(() => ({}));
      throw new Error(d.detail || `HTTP ${res.status}`);
    }
    const data = await res.json();
    const fullUrl = location.origin + data.url;
    // 弹窗显示链接 + 一键复制
    const overlay = document.createElement("div");
    overlay.className = "my-modal-overlay";
    overlay.style.zIndex = "3000";
    overlay.innerHTML = `
      <div class="my-modal" style="max-width:520px">
        <div class="my-modal-header">
          <h3>分享链接生成成功</h3>
          <button class="my-modal-close">×</button>
        </div>
        <div class="my-modal-body">
          <p style="margin:0 0 10px;color:#6B7280;font-size:13px">
            金额已自动隐去（总资金 / 各仓位金额 / 现金 / 手续费），
            保留代码、名称、评分、权重、点评，30 天后自动失效
          </p>
          <input type="text" id="share-link-input" readonly value="${fullUrl}"
            style="width:100%;padding:10px 12px;border:1px solid #E5E7EB;border-radius:8px;font-size:14px;font-family:monospace;background:#FAFAFA">
          <div style="display:flex;gap:8px;margin-top:12px">
            <button class="diagnose-btn" id="share-copy-btn">复制链接</button>
            <button class="my-btn-secondary" id="share-preview-btn">预览</button>
          </div>
        </div>
      </div>
    `;
    document.body.appendChild(overlay);
    overlay.querySelector(".my-modal-close").onclick = () => overlay.remove();
    overlay.onclick = e => { if (e.target === overlay) overlay.remove(); };
    overlay.querySelector("#share-copy-btn").onclick = async () => {
      try {
        await navigator.clipboard.writeText(fullUrl);
        showToast("已复制", "gain");
      } catch (_) {
        // fallback: select + execCommand
        const input = overlay.querySelector("#share-link-input");
        input.select();
        document.execCommand("copy");
        showToast("已复制", "gain");
      }
    };
    overlay.querySelector("#share-preview-btn").onclick = () => {
      window.open(data.url, "_blank");
    };
  } catch (e) {
    showToast(`生成失败：${e.message}`, "loss");
  }
}

function exportReport(format) {
  window.open(`/api/export/${format}`, "_blank");
}

// ─────────────────────────────────────────────
// GSAP 动画工具函数
// ─────────────────────────────────────────────

// 星级入场动画（逐星点亮）
function animateStars(container, targetStars, delay = 0) {
  const svgs = container.querySelectorAll(".star-icon");
  svgs.forEach((svg, i) => {
    const shouldFill = i < Math.floor(targetStars) || (i === Math.floor(targetStars) && targetStars % 1 >= 0.5);
    if (!shouldFill) return;
    gsap.to(svg, {
      delay: delay + i * 0.12,
      duration: 0.01,
      onComplete: () => {
        svg.classList.add("filled");
        gsap.fromTo(svg,
          { scale: 1.6 },
          { scale: 1, duration: 0.3, ease: "back.out(2)" }
        );
      }
    });
  });
}

// 数字滚动动画
function animateNumber(el, from, to, prefix, suffix, decimals, delay = 0) {
  const obj = { v: from };
  gsap.to(obj, {
    v: to,
    duration: 1.2,
    delay,
    ease: "power2.out",
    onUpdate: () => {
      const num = obj.v;
      let str;
      if (suffix === "%" && decimals === 2) {
        str = num.toFixed(2);
      } else if (decimals === 0) {
        str = Math.round(num).toLocaleString("zh-CN");
      } else {
        str = num.toFixed(decimals);
      }
      el.textContent = prefix + str + suffix;
    }
  });
}

// ─────────────────────────────────────────────
// 工具
// ─────────────────────────────────────────────
function buildStarSVGs(n) {
  return Array.from({ length: n }, () =>
    `<svg class="star-icon" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
      <path d="M12 2l3.09 6.26L22 9.27l-5 4.87 1.18 6.88L12 17.77l-6.18 3.25L7 14.14 2 9.27l6.91-1.01L12 2z"/>
    </svg>`
  ).join("");
}

function escHtml(str) {
  if (!str) return "";
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

// ─────────────────────────────────────────────
// 数据可用性徽章（统一错误内联提示）
// level: "error" 失败/缺失 · "warn" 过期/陈旧 · "info" 停用/不适用（已知状态）
// reason 会进 title，hover 可见；label 默认按 level 给文案
// ─────────────────────────────────────────────
function fvBadge(reason, level = "error", label = null) {
  const META = {
    error: { cls: "fv-error", icon: "⚠", text: "数据缺失" },
    warn:  { cls: "fv-warn",  icon: "⏰", text: "数据陈旧" },
    info:  { cls: "fv-info",  icon: "ⓘ", text: "暂不支持" },
  };
  const m = META[level] || META.error;
  const lbl = label || m.text;
  const safeReason = escHtml(reason || lbl);
  return `<span class="fv-badge ${m.cls}" title="${safeReason}">${m.icon} ${escHtml(lbl)}</span>`;
}

// 检查股票有没有"数据获取失败"的明细（用于显示重诊按钮）
function hasAnyDataFailure(stock) {
  if (!stock || !stock.dimensions) return false;
  for (const dim of Object.values(stock.dimensions)) {
    for (const d of (dim.details || [])) {
      const v = String(d.value || "");
      if (v.includes("获取失败") || v.includes("请求超时") || d.status === "na") return true;
    }
    if ((dim.errors || []).length > 0) return true;
  }
  return false;
}

// 单独重诊一只股票，结果替换该卡片（不影响其他股票，不重诊整页）
async function refetchStock(code, btn) {
  if (!btn) return;
  btn.disabled = true;
  const originalText = btn.textContent;
  btn.textContent = "重诊中…";
  try {
    const resp = await fetch("/api/diagnose", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ stock_codes: [code] }),
    });
    if (!resp.ok) throw new Error("HTTP " + resp.status);
    const data = await resp.json();
    const fresh = data.stocks && data.stocks[0];
    if (!fresh) throw new Error("无数据");

    // 在 DOM 里找到该 code 的卡片并替换
    const oldCard = document.querySelector(`.diagnosis-card[data-code="${code}"]`);
    if (!oldCard) throw new Error("卡片不存在");
    // 重诊时清掉 K 线渲染锁，buildDiagnosisCard 内的 setTimeout 才能重新渲
    _diagKlineLoaded.delete(code);
    const newCard = buildDiagnosisCard(fresh);
    oldCard.replaceWith(newCard);

    // 触发该卡片内星级和进度条动画
    newCard.querySelectorAll(".star-display").forEach(display => {
      const t = parseFloat(display.dataset.stars || "0");
      const svgs = display.querySelectorAll(".star-icon");
      svgs.forEach((svg, i) => {
        const fill = i < Math.floor(t) || (i === Math.floor(t) && t % 1 >= 0.5);
        if (fill) svg.classList.add("filled");
      });
    });
    newCard.querySelectorAll("[data-counter]").forEach(el => {
      const v = parseFloat(el.dataset.counter || "0");
      const prefix = el.dataset.prefix || "";
      const suffix = el.dataset.suffix || "";
      const decimals = parseInt(el.dataset.decimals || "1");
      let str = decimals === 0 ? Math.round(v).toLocaleString("zh-CN") : v.toFixed(decimals);
      el.textContent = prefix + str + suffix;
    });
    newCard.querySelectorAll(".dim-bar-fill").forEach((bar, idx) => {
      const target = bar.style.width;
      if (target && target !== "0%" && target !== "NaN%") {
        gsap.fromTo(bar, { scaleX: 0 }, { scaleX: 1, duration: 0.5, ease: "power3.out", delay: idx * 0.02 });
      }
    });

    // 异步重拉该股的 AI 点评
    fetchCommentariesAsync([fresh]);
  } catch (e) {
    btn.disabled = false;
    btn.textContent = originalText;
    alert("重诊失败：" + e.message);
  }
}

// ─────────────────────────────────────────────
// 异步加载 AI 点评（mode 根据当前视图决定）
// ─────────────────────────────────────────────
async function fetchCommentariesAsync(stocks, modeOverride) {
  const mode = modeOverride || (getCurrentView() === "diagnose" ? "deep" : "portfolio");
  await Promise.all(stocks.map(async (stock) => {
    const box = document.getElementById("commentary-box-" + stock.code);
    if (!box) return;

    const textEl = box.querySelector(".commentary-text");
    const spinEl = box.querySelector(".commentary-loading");
    if (mode === "deep" && spinEl) {
      spinEl.innerHTML = spinEl.innerHTML.replace("正在生成 AI 点评...",
        "深度模式：拉取新闻 + 财报趋势 + 机构评级 + 三段式点评（约 30 秒）");
    }

    try {
      const resp = await fetch("/api/commentary", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ stock, mode }),
      });
      const result = await resp.json();
      if (spinEl) spinEl.remove();
      if (result.commentary) {
        textEl.innerHTML = escHtml(result.commentary).replace(/\n+/g, "<br><br>");
        gsap.from(textEl, { opacity: 0, y: 6, duration: 0.4, ease: "power2.out" });
        // 深度模式：把上下文渲染到点评下方
        if (mode === "deep" && result.context) {
          const ctxEl = buildDeepContext(result.context);
          textEl.parentNode.insertBefore(ctxEl, textEl.nextSibling);
          gsap.from(ctxEl, { opacity: 0, y: 8, duration: 0.4, delay: 0.2, ease: "power2.out" });
        }
      } else {
        textEl.textContent = "点评生成失败，请参考上方指标。";
        textEl.style.color = "var(--text-4)";
      }
    } catch {
      if (spinEl) spinEl.remove();
      if (textEl) { textEl.textContent = "点评生成失败，请参考上方指标。"; textEl.style.color = "var(--text-4)"; }
    }
  }));
}

// 深度模式：把新闻 + 财报趋势 + 机构评级渲染在点评下面
function buildDeepContext(ctx) {
  const wrap = document.createElement("div");
  wrap.className = "deep-context";

  // 机构评级
  const rating = ctx.rating;
  if (rating && (rating.consensus || (rating.items && rating.items.length))) {
    const c = rating.consensus || {};
    const cBlock = document.createElement("div");
    cBlock.className = "ctx-block";
    cBlock.innerHTML = `
      <div class="ctx-h">机构评级 · 近 30 条</div>
      <div class="ctx-rating">
        <span class="rating-pill rp-up">买入/增持 ${c.bullish || 0}</span>
        <span class="rating-pill rp-mid">中性 ${c.neutral || 0}</span>
        <span class="rating-pill rp-down">减持 ${c.bearish || 0}</span>
      </div>
      <ul class="ctx-list">${(rating.items || []).slice(0, 5).map(it => `
        <li>
          <span class="ctx-date">${escHtml(it.date)}</span>
          <span class="ctx-inst">${escHtml(it.institute)}</span>
          <span class="ctx-rate">${escHtml(it.rating)}</span>
          ${it.target && it.target !== "nan" ? `<span class="ctx-target">目标 ${escHtml(it.target)}</span>` : ""}
        </li>`).join("")}</ul>`;
    wrap.appendChild(cBlock);
  }

  // 财报趋势
  const trend = ctx.earnings_trend;
  if (trend && trend.trend && trend.trend.length) {
    const block = document.createElement("div");
    block.className = "ctx-block";
    block.innerHTML = `
      <div class="ctx-h">近 5 期财报趋势</div>
      <table class="ctx-table"><thead><tr>
        <th>报告期</th><th>营收</th><th>营收同比</th><th>净利</th><th>净利同比</th><th>ROE</th>
      </tr></thead><tbody>${trend.trend.map(q => `
        <tr>
          <td>${escHtml(q.period)}</td>
          <td>${escHtml(q.revenue)}</td>
          <td>${escHtml(q.revenue_yoy)}</td>
          <td>${escHtml(q.profit)}</td>
          <td>${escHtml(q.profit_yoy)}</td>
          <td>${escHtml(q.roe)}</td>
        </tr>`).join("")}</tbody></table>`;
    wrap.appendChild(block);
  }

  // 催化剂事件已经在卡片下方紧凑显示，deep mode 不再重复渲染

  // 新闻
  const news = ctx.news;
  if (news && news.items && news.items.length) {
    const block = document.createElement("div");
    block.className = "ctx-block";
    block.innerHTML = `
      <div class="ctx-h">近期新闻 · ${news.items.length} 条</div>
      <ul class="ctx-news">${news.items.map(n => `
        <li>
          <div class="news-title">${escHtml(n.title)}</div>
          <div class="news-meta">${escHtml(n.time)}${n.source ? "  ·  " + escHtml(n.source) : ""}</div>
        </li>`).join("")}</ul>`;
    wrap.appendChild(block);
  }
  return wrap;
}

// ─────────────────────────────────────────────
// 页面初始化（Enter 键根据当前视图触发对应提交）
// ─────────────────────────────────────────────
document.addEventListener("DOMContentLoaded", () => {
  document.addEventListener("keydown", e => {
    if (e.key !== "Enter" || e.shiftKey) return;
    const active = document.activeElement;
    if (!active) return;
    const view = getCurrentView();
    if (view === "diagnose" && active.classList.contains("diag-stock-input")) {
      runDiagnoseOnly();
    } else if (view === "allocation" &&
               (active.classList.contains("stock-input") || active.id === "capital-input")) {
      runDiagnosis();
    }
  });
});


// ═══════════════════════════════════════════════════════════
// 「我的」 — 自选 / 持仓 / 看好理由
// （顶部状态 _myCurrentTab / _MY_TAB_META / _MY_CAPITAL_KEY 已在文件首部声明）
// ═══════════════════════════════════════════════════════════

function switchMyTab(t) {
  if (!_MY_TAB_META[t]) return;
  _myCurrentTab = t;
  document.querySelectorAll(".my-tab").forEach(b => {
    b.classList.toggle("active", b.dataset.mytab === t);
  });
  // 持仓 tab 才显示总资产栏 + 三大卡
  const capBar = document.getElementById("my-capital-bar");
  if (capBar) capBar.style.display = (t === "portfolio") ? "flex" : "none";
  const statsGrid = document.getElementById("my-stats-grid");
  if (statsGrid) statsGrid.style.display = (t === "portfolio") ? "grid" : "none";
  loadMyList(t);
}

// 事件委托：所有 .my-* 交互绑在稳定的父容器 #view-my 上，
// 即使后续重新渲染列表，事件依然有效
document.getElementById("view-my").addEventListener("click", e => {
  const tabBtn = e.target.closest(".my-tab");
  if (tabBtn) {
    e.preventDefault();
    switchMyTab(tabBtn.dataset.mytab);
    return;
  }
  // 板块 chip 切换
  const chip = e.target.closest(".my-chip");
  if (chip) {
    e.preventDefault();
    const name = chip.dataset.industry || null;
    _myIndustryFilter = (name === _myIndustryFilter) ? null : name;
    renderMyList(_myLastItems, _myCurrentTab, _myLastSpot);
    return;
  }
  if (e.target.closest("#my-add-btn")) {
    e.preventDefault();
    openMyModal(null);
    return;
  }
  // 列表内 action 按钮（买入/卖出/编辑/诊股/删除）通过 data-my-action 委托
  const actionBtn = e.target.closest("[data-my-action]");
  if (actionBtn) {
    e.preventDefault();
    const id = parseInt(actionBtn.dataset.id);
    const code = actionBtn.dataset.code;
    const action = actionBtn.dataset.myAction;
    if (action === "edit")      openMyEdit(id);
    else if (action === "diag") diagnoseMyOne(code);
    else if (action === "del")  deleteMyItem(id);
    else if (action === "buy")  openTradeModal("buy", code);
    else if (action === "sell") openTradeModal("sell", code);
    else if (action === "tx")   openTxModal(code);
  }
});

// 弹窗事件
document.getElementById("my-modal-close").addEventListener("click", closeMyModal);
document.getElementById("my-form-cancel").addEventListener("click", closeMyModal);
document.getElementById("my-modal-overlay").addEventListener("click", e => {
  if (e.target.id === "my-modal-overlay") closeMyModal();
});
document.getElementById("my-form-submit").addEventListener("click", submitMyForm);

// 总资产输入：千分位 + 两位小数 + 持久化 + 触发占比重算
const _fmtCap = n => Number(n).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

(function setupMyCapital() {
  const el = document.getElementById("my-capital-input");
  if (!el) return;
  const saved = localStorage.getItem(_MY_CAPITAL_KEY);
  if (saved) el.value = _fmtCap(saved);

  // 输入中：只清掉非数字非点字符，不强制千分位（避免光标跳）
  el.addEventListener("input", () => {
    let raw = el.value.replace(/[^0-9.]/g, "");
    // 只保留第一个点
    const firstDot = raw.indexOf(".");
    if (firstDot !== -1) {
      raw = raw.slice(0, firstDot + 1) + raw.slice(firstDot + 1).replace(/\./g, "");
    }
    if (raw !== el.value) el.value = raw;
  });

  function persistAndRerender() {
    const raw = el.value.replace(/[^0-9.]/g, "");
    const num = parseFloat(raw);
    if (!isNaN(num) && num > 0) {
      el.value = _fmtCap(num);
      localStorage.setItem(_MY_CAPITAL_KEY, String(num));
    } else {
      el.value = "";
      localStorage.removeItem(_MY_CAPITAL_KEY);
    }
    if (_myCurrentTab === "portfolio") loadMyList("portfolio");
  }
  el.addEventListener("blur", persistAndRerender);
  el.addEventListener("keydown", e => { if (e.key === "Enter") persistAndRerender(); });
})();

function getMyCapital() {
  const raw = localStorage.getItem(_MY_CAPITAL_KEY);
  return raw ? Number(raw) : 0;
}

// 各异步数据源加载状态（用于顶部 my-data-errors 徽章）
// success | error | undefined（未加载/进行中）
const _myDataStatus = { spot: undefined, industry: undefined, kline: undefined, risks: undefined };

function _setMyDataStatus(key, status, reason = "") {
  _myDataStatus[key] = { status, reason };
  renderMyDataErrors();
}

function renderMyDataErrors() {
  const el = document.getElementById("my-data-errors");
  if (!el) return;
  const LABELS = {
    spot:     "现价",
    industry: "板块",
    kline:    "K 线",
    risks:    "风险扫描",
  };
  const badges = [];
  for (const [key, label] of Object.entries(LABELS)) {
    const s = _myDataStatus[key];
    if (s && s.status === "error") {
      badges.push(fvBadge(s.reason || `${label}加载失败`, "error", label));
    }
  }
  el.innerHTML = badges.join(" ");
}

async function loadMyList(type) {
  const listEl = document.getElementById("my-list");
  const emptyEl = document.getElementById("my-empty");
  listEl.innerHTML = '<div style="text-align:center;padding:30px;color:#9CA3AF;font-size:13px">加载中…</div>';
  emptyEl.style.display = "none";

  // 重置状态
  _myDataStatus.spot = _myDataStatus.industry = _myDataStatus.kline = undefined;
  renderMyDataErrors();

  try {
    const res = await fetch(`/api/my/list?type=${encodeURIComponent(type)}`);
    if (!res.ok) throw new Error("加载失败");
    const data = await res.json();
    renderMyList(data.items, type, null);
    if (data.items && data.items.length > 0) {
      loadMySpot(data.items, type);          // 异步拉现价
      enrichIndustriesIfNeeded(data.items, type);  // 异步补板块
      loadMyKlines(data.items, type);        // 异步拉 K 线
    }
  } catch (e) {
    listEl.innerHTML = `<div style="text-align:center;padding:30px;color:#DC2626;font-size:13px">加载失败：${e.message}</div>`;
  }
}

async function enrichIndustriesIfNeeded(items, type) {
  // 没缺就跳；有补全请求在跑也跳
  const hasMissing = items.some(it => !it.industry);
  if (!hasMissing || _myEnrichInflight) return;
  _myEnrichInflight = true;
  try {
    const res = await fetch("/api/my/enrich_industries", { method: "POST" });
    if (!res.ok) {
      _setMyDataStatus("industry", "error", `HTTP ${res.status}：板块信息获取失败`);
      return;
    }
    const data = await res.json();
    _setMyDataStatus("industry", "success");
    if (data.updated > 0 && _myCurrentTab === type) {
      // 直接更新内存里的 items，再 re-render（无需重打 /list）
      items.forEach(it => {
        if (!it.industry && data.items[it.code]) it.industry = data.items[it.code];
      });
      renderMyList(items, type, _myLastSpot);
    }
  } catch (e) {
    _setMyDataStatus("industry", "error", `板块补全失败：${e.message}`);
  }
  finally { _myEnrichInflight = false; }
}

async function loadMySpot(items, type) {
  // 在当前 type 仍然激活时才更新
  const codes = items.map(it => it.code).join(",");
  try {
    const res = await fetch(`/api/my/spot?codes=${encodeURIComponent(codes)}`);
    if (!res.ok) {
      _setMyDataStatus("spot", "error", `HTTP ${res.status}：现价接口失败`);
      return;
    }
    const data = await res.json();
    _setMyDataStatus("spot", "success");
    if (_myCurrentTab === type) {
      _myLastSpot = data.items || {};
      renderMyList(items, type, _myLastSpot);
      updateDataStamp();
    }
  } catch (e) {
    _setMyDataStatus("spot", "error", `现价拉取失败：${e.message}`);
  }
}

function updateDataStamp() {
  const el = document.getElementById("my-data-stamp");
  if (!el) return;
  // 找 spot 里任意一个 date（Sina 返回 YYYY-MM-DD）
  let date = "";
  for (const code in _myLastSpot) {
    const s = _myLastSpot[code];
    if (s && s.date) { date = s.date; break; }
  }
  if (!date) { el.textContent = ""; return; }
  // 判断是否是今天
  const today = new Date().toISOString().slice(0, 10);
  const label = date === today ? "今日" : "最近交易日";
  el.innerHTML = `数据更新：<strong>${escapeHtml(date)} 15:00</strong>（${label}） · 名称 + 板块当日存盘，盘后刷新`;
}

function renderMyList(items, type, spotMap) {
  const listEl = document.getElementById("my-list");
  const emptyEl = document.getElementById("my-empty");
  const emptyTypeEl = document.getElementById("my-empty-type");

  // 缓存以供 trade modal 查询
  _myLastItems = items || [];
  if (spotMap) _myLastSpot = spotMap;

  if (type === "portfolio") updateCapitalSummary(items, spotMap);

  // 板块 chips
  renderIndustryChips(items, type);

  if (!items || items.length === 0) {
    listEl.innerHTML = "";
    emptyTypeEl.textContent = _MY_TAB_META[type].emptyText;
    emptyEl.style.display = "block";
    return;
  }

  emptyEl.style.display = "none";

  // 板块过滤
  const filtered = _myIndustryFilter
    ? items.filter(it => shortIndustry(it.industry) === _myIndustryFilter)
    : items;

  if (filtered.length === 0) {
    listEl.innerHTML = `<div style="text-align:center;padding:30px;color:#9CA3AF;font-size:13px">该板块下没有股票</div>`;
    return;
  }

  const capital = type === "portfolio" ? getMyCapital() : 0;
  listEl.innerHTML = filtered.map(item => {
    const spot = spotMap ? spotMap[item.code] : null;
    return renderMyItem(item, type, capital, spot);
  }).join("");

  // ── 上涨语义动画 ──
  if (!spotMap) {
    // 初次渲染（spot 未到）：仅卡片 stagger fade-up
    staggerFadeUp(listEl.querySelectorAll(".my-item"));
  } else {
    // 数据到位：数字 count-up + 正涨幅胶囊微弹
    animateAllCountUps(listEl);
    bouncePositiveChips(listEl);
  }

  // K 线 sparkline：spot 未到时显示骨架，K 数据到位则画图
  filtered.forEach(it => {
    if (_myKlines[it.code]) {
      renderItemChart(it.code);
    } else {
      renderItemChartSkeleton(it.code);
    }
  });
}

function renderIndustryChips(items, type) {
  const chipsEl = document.getElementById("my-chips");
  if (!chipsEl) return;
  if (!items || items.length === 0) { chipsEl.innerHTML = ""; return; }

  // 统计每个 short industry 的数量
  const counts = new Map();
  items.forEach(it => {
    const k = shortIndustry(it.industry);
    counts.set(k, (counts.get(k) || 0) + 1);
  });

  // 「其他」放到最后；其它按数量降序
  const entries = Array.from(counts.entries());
  entries.sort((a, b) => {
    if (a[0] === "其他") return 1;
    if (b[0] === "其他") return -1;
    return b[1] - a[1];
  });

  // 只有一个板块时不显示 chips（没意义）
  if (entries.length < 2) { chipsEl.innerHTML = ""; return; }

  let html = `<button class="my-chip ${_myIndustryFilter === null ? "active" : ""}" data-industry="">全部<span class="my-chip-count">${items.length}</span></button>`;
  entries.forEach(([name, count]) => {
    html += `<button class="my-chip ${_myIndustryFilter === name ? "active" : ""}" data-industry="${escapeHtml(name)}">${escapeHtml(name)}<span class="my-chip-count">${count}</span></button>`;
  });
  chipsEl.innerHTML = html;
}

// 持仓汇总：基于「市值」而非"成本"。spot 未到位时用成本兜底
function updateCapitalSummary(items, spotMap) {
  // 旧 inline summary 字段不再使用（由三大卡接管），清空即可
  const summaryEl = document.getElementById("my-capital-summary");
  if (summaryEl) summaryEl.textContent = "";

  const capital = getMyCapital();
  let invested = 0;
  let marketValue = 0;
  let todayPnL = 0;
  let hasMarket = false;
  let hasItems = false;
  const todayYmd = new Date().toLocaleDateString("sv-SE");
  (items || []).forEach(it => {
    if (!it.cost_price || !it.shares) return;
    hasItems = true;
    invested += it.cost_price * it.shares;
    const sp = spotMap ? spotMap[it.code] : null;
    if (sp && sp.price) {
      marketValue += sp.price * it.shares;
      hasMarket = true;
      // 今日起点：当天建仓 → cost_price；否则 → prev_close
      const addedDate = it.added_at ? new Date(it.added_at * 1000).toLocaleDateString("sv-SE") : "";
      const isAddedToday = addedDate && addedDate === todayYmd;
      const start = isAddedToday ? it.cost_price : sp.prev_close;
      if (start) {
        todayPnL += (sp.price - start) * it.shares;
      }
    }
  });

  updateStatsCards({
    hasItems,
    hasMarket,
    capital,
    invested,
    marketValue,
    todayPnL,
  });
}

// 三大卡渲染（总市值 / 盈亏 / 仓位）
function updateStatsCards(state) {
  const fmt = n => Number(n).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const marketEl    = document.getElementById("stat-market");
  const marketSub   = document.getElementById("stat-market-sub");
  const pnlEl       = document.getElementById("stat-pnl");
  const pnlSub      = document.getElementById("stat-pnl-sub");
  const ratioEl     = document.getElementById("stat-ratio");
  const cashEl      = document.getElementById("stat-cash");
  if (!marketEl) return;

  // 重置 class
  pnlEl.classList.remove("gain", "loss");
  pnlSub.classList.remove("gain", "loss");

  if (!state.hasItems) {
    marketEl.textContent = "—";
    marketSub.textContent = "投入 —";
    pnlEl.textContent = "—";
    pnlSub.textContent = "—";
    ratioEl.textContent = "—";
    cashEl.textContent = "现金 —";
    return;
  }

  const { hasMarket, capital, invested, marketValue } = state;

  // 卡 1：总市值（spot 未到则骨架）
  if (hasMarket) {
    marketEl.innerHTML = `<span data-countup="${marketValue}" data-format="currency">¥${fmt(marketValue)}</span>`;
    marketSub.textContent = `投入 ¥${fmt(invested)}`;
  } else {
    marketEl.innerHTML = `<span class="skel skel-w-10">¥000,000.00</span>`;
    marketSub.textContent = `投入 ¥${fmt(invested)}`;
  }

  // 卡 2：今日盈亏（仅当日，基于 spot 准确；累计依赖用户填写的成本，不一定可靠）
  //   Big = Σ (price − prev_close) × shares
  //   率  = 今日盈亏 / 当日总市值（marketValue），无须依赖用户填 capital
  const todayPnL = state.todayPnL;
  if (hasMarket && marketValue > 0) {
    const cls = todayPnL >= 0 ? "gain" : "loss";
    const sign = todayPnL >= 0 ? "+" : "−";
    pnlEl.classList.add(cls);
    pnlEl.innerHTML = `<span data-countup="${todayPnL}" data-format="currency_signed">${sign}¥${fmt(Math.abs(todayPnL))}</span>`;

    const todayPct = (todayPnL / marketValue) * 100;
    pnlSub.classList.add(cls);
    pnlSub.innerHTML = `<span data-countup="${todayPct}" data-format="pct">${sign}${Math.abs(todayPct).toFixed(2)}%</span> / 总市值`;
  } else {
    pnlEl.innerHTML = `<span class="skel skel-w-12">+¥00,000.00</span>`;
    pnlSub.innerHTML = `<span class="skel skel-w-10">+0.00% / 总市值</span>`;
  }

  // 卡 3：仓位 + 现金
  if (capital && hasMarket) {
    const ratio = (marketValue / capital * 100);
    const cash = Math.max(capital - marketValue, 0);
    ratioEl.innerHTML = `<span data-countup="${ratio}" data-format="pct_abs">${ratio.toFixed(2)}%</span>`;
    cashEl.innerHTML = `现金 <span data-countup="${cash}" data-format="currency">¥${fmt(cash)}</span>`;
  } else if (capital) {
    ratioEl.innerHTML = `<span class="skel skel-w-6">00.00%</span>`;
    cashEl.innerHTML = `现金 <span class="skel skel-w-10">¥000,000.00</span>`;
  } else {
    ratioEl.textContent = "—";
    cashEl.textContent = "设总资产可见仓位";
  }

  // 触发 count-up
  if (hasMarket) {
    animateAllCountUps(document.getElementById("my-stats-grid"));
  }
}

function renderMyItem(item, type, capital = 0, spot = null) {
  const isPortfolio = type === "portfolio";
  // 名称优先用 holdings 表缓存（周更不变），其次用 spot 实时返回，再次骨架占位
  const cachedName = item.name ? String(item.name).trim().replace(/\s+/g, "") : "";
  const spotName = spot?.name ? spot.name.trim().replace(/\s+/g, "") : "";
  const displayName = cachedName || spotName;
  const fmt2 = n => Number(n).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  // 名称：有缓存就直接显示，没缓存才骨架占位（固定 5 字符宽）
  const nameHtml = displayName
    ? `<span class="my-item-name">${escapeHtml(displayName)}</span>`
    : `<span class="my-item-name skel skel-w-5">名称占位</span>`;
  // 自选项里若该股已持仓，加 has_position 标记（自选 ⊇ 持仓 的可视化）
  const heldBadgeHtml = (!isPortfolio && item.has_position)
    ? `<span class="my-item-badge-held">已持仓</span>` : "";
  // 板块标签：ETF/LOF/封基 跟市场徽章已重复，不再显示行业 tag
  const isFund = ["ETF", "LOF", "封基"].includes(item.industry || "");
  const industryHtml = isFund
    ? ""
    : (item.industry
        ? `<span class="my-item-industry">${escapeHtml(shortIndustry(item.industry))}</span>`
        : `<span class="my-item-industry skel skel-w-4">板块</span>`);

  // ── 第 1 行：
  //   持仓 → 盈亏大字（突出）+ 今日涨跌
  //   自选 → 现价大字 + 今日涨跌（无盈亏可显）
  const hasPosition = isPortfolio && item.cost_price && item.shares;
  let priceRowHtml;
  if (hasPosition) {
    // 持仓：大字 = 累计盈亏（含已实现 + 浮动）；小字 = 今日盈亏（金额 + 涨跌%）
    if (spot?.price) {
      const invested = item.cost_price * item.shares;
      const market = spot.price * item.shares;
      const unrealized = market - invested;
      const realized = item.realized_pnl || 0;   // 历次卖出累计的已实现
      const pnl = unrealized + realized;          // 总累计 = 已实现 + 浮动
      const pnlPct = invested > 0 ? (unrealized / invested * 100) : 0;   // 仅浮动比，避免实现部分被多次除
      const cls = pnl >= 0 ? "gain" : (pnl < 0 ? "loss" : "neutral");
      const sign = pnl > 0 ? "+" : (pnl < 0 ? "−" : "");
      // 今日起点：用户今天才建仓 → 起点 = 成本价；否则 = 昨日收盘
      // （否则"今日盈亏 = (现价 - 昨收) × 股数"对当天才建仓的票会算成「自己未持有时段的涨跌」，不符合用户直觉）
      const addedDate = item.added_at
        ? new Date(item.added_at * 1000).toLocaleDateString("sv-SE")
        : "";
      const todayYmd = new Date().toLocaleDateString("sv-SE");
      const isAddedToday = addedDate && addedDate === todayYmd;
      const todayStart = isAddedToday ? item.cost_price : spot.prev_close;
      const hasTodayPnl = todayStart != null && todayStart > 0;
      const todayPnl = hasTodayPnl ? (spot.price - todayStart) * item.shares : null;
      // 涨跌% 同步切换基准：当天建仓的以 cost 为基准，否则用 spot.change_pct（即 vs 昨收）
      const todayChgPct = isAddedToday && hasTodayPnl
        ? ((spot.price - todayStart) / todayStart * 100)
        : spot.change_pct;
      let todayHtml = "";
      if (spot.is_halted) {
        todayHtml = `<span class="my-item-change neutral">今日 停牌</span>`;
      } else if (hasTodayPnl && todayPnl != null) {
        const tCls = todayPnl > 0 ? "gain" : (todayPnl < 0 ? "loss" : "neutral");
        const tSign = todayPnl > 0 ? "+" : (todayPnl < 0 ? "−" : "");
        const chgStr = todayChgPct != null
          ? ` (${(todayChgPct > 0 ? "+" : (todayChgPct < 0 ? "−" : "")) + Math.abs(todayChgPct).toFixed(2)}%)`
          : "";
        todayHtml = `<span class="my-item-change ${tCls}">今日 ${tSign}¥${fmt2(Math.abs(todayPnl))}${chgStr}</span>`;
      } else if (spot.change_pct != null) {
        const chg = spot.change_pct;
        const chgCls = chg > 0 ? "gain" : (chg < 0 ? "loss" : "neutral");
        todayHtml = `<span class="my-item-change ${chgCls}">今日 ${(chg > 0 ? "+" : (chg < 0 ? "−" : "")) + Math.abs(chg).toFixed(2)}%</span>`;
      }
      priceRowHtml = `
        <div class="my-item-row my-item-row-price">
          <span class="my-item-pnl ${cls}">
            <span data-countup="${pnl}" data-format="currency_signed">${sign}¥${fmt2(Math.abs(pnl))}</span>
            <span class="my-item-pnl-pct">(<span data-countup="${pnlPct}" data-format="pct">${sign}${Math.abs(pnlPct).toFixed(2)}%</span>)</span>
          </span>
          ${todayHtml}
        </div>
      `;
    } else {
      priceRowHtml = `
        <div class="my-item-row my-item-row-price">
          <span class="my-item-pnl skel skel-w-16">+¥00,000.00 (+0.00%)</span>
          <span class="my-item-change skel skel-w-10">今日 +0.00%</span>
        </div>
      `;
    }
  } else {
    // 自选：大字 = 现价
    if (spot?.price != null) {
      const chg = spot.change_pct;
      let chgCls = "neutral";
      if (chg != null) chgCls = chg > 0 ? "gain" : (chg < 0 ? "loss" : "neutral");
      priceRowHtml = `
        <div class="my-item-row my-item-row-price">
          <span class="my-item-price" data-countup="${spot.price}" data-format="price">¥${spot.price.toFixed(3)}</span>
          ${chg != null ? `<span class="my-item-change ${chgCls}">今日 <span data-countup="${chg}" data-format="pct">${(chg > 0 ? "+" : (chg < 0 ? "−" : "")) + Math.abs(chg).toFixed(2)}%</span></span>` : ""}
        </div>
      `;
    } else {
      priceRowHtml = `
        <div class="my-item-row my-item-row-price">
          <span class="my-item-price skel skel-w-8">¥0000.00</span>
          <span class="my-item-change skel skel-w-10">今日 +0.00%</span>
        </div>
      `;
    }
  }

  // ── 第 2 行：持仓 — 成本 / 现价 / 持股 / 投入 / 市值（盈亏已挪到第 1 行大字）──
  let positionRowHtml = "";
  let ratioRowHtml = "";
  if (hasPosition) {
    const invested = item.cost_price * item.shares;
    const parts = [];

    // 成本 / 现价 / 持股 / 投入 / 市值（今日盈亏已挪到第 1 行小字）
    parts.push(`<span>成本 <strong>¥${item.cost_price.toFixed(3)}</strong></span>`);
    if (spot?.price) {
      parts.push(`<span>现价 <strong data-countup="${spot.price}" data-format="price">¥${spot.price.toFixed(3)}</strong></span>`);
    } else {
      parts.push(`<span>现价 <strong class="skel skel-w-6">¥000.000</strong></span>`);
    }
    parts.push(`<span>持股 <strong>${item.shares}</strong></span>`);
    parts.push(`<span>投入 <strong>¥${fmt2(invested)}</strong></span>`);

    if (spot?.price) {
      const market = spot.price * item.shares;
      parts.push(`<span>市值 <strong data-countup="${market}" data-format="currency">¥${fmt2(market)}</strong></span>`);
    } else {
      parts.push(`<span>市值 <strong class="skel skel-w-10">¥000,000.00</strong></span>`);
    }
    positionRowHtml = `<div class="my-item-row">${parts.join("")}</div>`;

    // ── 第 3 行：占比 + 目标 ──
    const ratioParts = [];
    if (capital > 0) {
      if (spot?.price) {
        const r = (spot.price * item.shares) / capital * 100;
        const rcls = r > 30 ? "warn" : "";
        ratioParts.push(`<span class="my-item-ratio ${rcls}">占总资产 <span data-countup="${r}" data-format="pct_abs">${r.toFixed(2)}%</span></span>`);
      } else {
        ratioParts.push(`<span class="my-item-ratio skel skel-w-12">占总资产 0.00%</span>`);
      }
    }
    if (item.target_pct)   ratioParts.push(`<span>目标涨幅 <strong>+${item.target_pct}%</strong></span>`);
    if (item.target_price) ratioParts.push(`<span>目标价 <strong>¥${item.target_price.toFixed(3)}</strong></span>`);
    if (ratioParts.length) ratioRowHtml = `<div class="my-item-row my-item-row-soft">${ratioParts.join("")}</div>`;
  } else {
    // 自选：只显示目标（如果填了）
    const ratioParts = [];
    if (item.target_pct)   ratioParts.push(`<span>目标涨幅 <strong>+${item.target_pct}%</strong></span>`);
    if (item.target_price) ratioParts.push(`<span>目标价 <strong>¥${item.target_price.toFixed(3)}</strong></span>`);
    if (ratioParts.length) ratioRowHtml = `<div class="my-item-row my-item-row-soft">${ratioParts.join("")}</div>`;
  }

  // ── 底部：看好 / 清仓条件 ──
  let bodyHtml = "";
  if (item.notes) {
    bodyHtml += `<div class="my-item-notes"><span class="my-item-notes-label">看好</span>${escapeHtml(item.notes)}</div>`;
  }
  if (item.sell_conditions) {
    bodyHtml += `<div class="my-item-notes" style="border-left-color:#DC2626"><span class="my-item-notes-label" style="color:#DC2626">清仓条件</span>${escapeHtml(item.sell_conditions)}</div>`;
  }

  return `
    <div class="my-item" data-id="${item.id}">
      <div class="my-item-head">
        <div class="my-item-title">
          <span class="my-item-code">${item.code}</span>
          ${nameHtml}
          ${marketBadgeHtml(item.code)}
          ${industryHtml}
          ${haltedBadgeHtml(item.code)}
          ${forecastBadgeHtml(item.code)}
          ${holdersBadgeHtml(item.code)}
          ${heldBadgeHtml}
        </div>
        <div class="my-item-actions">
          <button class="my-icon-btn primary" data-my-action="buy" data-code="${item.code}">买入</button>
          ${(isPortfolio || item.has_position) ? `<button class="my-icon-btn" data-my-action="sell" data-code="${item.code}">卖出</button>` : ""}
          <button class="my-icon-btn" data-my-action="tx" data-code="${item.code}">流水</button>
          <button class="my-icon-btn" data-my-action="diag" data-code="${item.code}">诊股</button>
          <button class="my-icon-btn" data-my-action="edit" data-id="${item.id}">编辑</button>
          <button class="my-icon-btn danger" data-my-action="del" data-id="${item.id}">删除</button>
        </div>
      </div>
      ${priceRowHtml}
      ${positionRowHtml}
      ${ratioRowHtml}
      ${bodyHtml}
      <div class="my-item-chart" data-code="${item.code}"></div>
    </div>
  `;
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, c => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  }[c]));
}

// 打开弹窗（item=null → 新增；item 对象 → 编辑）
function openMyModal(item) {
  const overlay = document.getElementById("my-modal-overlay");
  const title = document.getElementById("my-modal-title");
  const portfolioFields = document.getElementById("my-form-portfolio-fields");

  const type = item ? item.type : _myCurrentTab;
  document.getElementById("my-form-type").value = type;
  document.getElementById("my-form-id").value = item ? item.id : "";

  const tabLabel = _MY_TAB_META[type].label;
  title.textContent = item ? `编辑${tabLabel}` : `添加${tabLabel}`;

  // 代码字段：编辑时不允许改
  const codeEl = document.getElementById("my-form-code");
  codeEl.value = item ? item.code : "";
  codeEl.disabled = !!item;

  // 持仓字段显隐
  portfolioFields.style.display = type === "portfolio" ? "block" : "none";

  document.getElementById("my-form-cost").value = item?.cost_price ?? "";
  document.getElementById("my-form-shares").value = item?.shares ?? "";
  document.getElementById("my-form-notes").value = item?.notes ?? "";
  document.getElementById("my-form-sell").value = item?.sell_conditions ?? "";
  document.getElementById("my-form-target-price").value = item?.target_price ?? "";
  document.getElementById("my-form-target-pct").value = item?.target_pct ?? "";
  document.getElementById("my-form-error").style.display = "none";

  overlay.classList.remove("is-hidden");
  setTimeout(() => codeEl.focus(), 50);
}

function closeMyModal() {
  document.getElementById("my-modal-overlay").classList.add("is-hidden");
}

async function openMyEdit(id) {
  const res = await fetch(`/api/my/list`);
  if (!res.ok) return;
  const data = await res.json();
  const item = (data.items || []).find(x => x.id === id);
  if (item) openMyModal(item);
}

async function submitMyForm() {
  const errEl = document.getElementById("my-form-error");
  const id = document.getElementById("my-form-id").value;
  const type = document.getElementById("my-form-type").value;
  const code = document.getElementById("my-form-code").value.trim();
  const cost_price = parseFloat(document.getElementById("my-form-cost").value) || null;
  const shares = parseInt(document.getElementById("my-form-shares").value) || null;
  const notes = document.getElementById("my-form-notes").value.trim() || null;
  const sell_conditions = document.getElementById("my-form-sell").value.trim() || null;
  const target_price = parseFloat(document.getElementById("my-form-target-price").value) || null;
  const target_pct = parseFloat(document.getElementById("my-form-target-pct").value) || null;

  if (!id && (!code || code.length !== 6)) {
    errEl.textContent = "请输入 6 位股票代码";
    errEl.style.display = "block";
    return;
  }

  try {
    let res;
    if (id) {
      res = await fetch(`/api/my/${id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ cost_price, shares, notes, sell_conditions, target_price, target_pct }),
      });
    } else {
      res = await fetch(`/api/my/add`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ code, type, cost_price, shares, notes, sell_conditions, target_price, target_pct }),
      });
    }
    if (!res.ok) {
      const data = await res.json().catch(() => ({}));
      throw new Error(data.detail || `HTTP ${res.status}`);
    }
    closeMyModal();
    loadMyList(_myCurrentTab);
  } catch (e) {
    errEl.textContent = "保存失败：" + e.message;
    errEl.style.display = "block";
  }
}

async function deleteMyItem(id) {
  if (!confirm("确定删除？")) return;
  try {
    const res = await fetch(`/api/my/${id}`, { method: "DELETE" });
    if (!res.ok) throw new Error("删除失败");
    loadMyList(_myCurrentTab);
  } catch (e) {
    alert("删除失败：" + e.message);
  }
}

// 从「我的」列表里点「诊股」→ 切到诊股页并自动填代码到第一个输入框
function diagnoseMyOne(code) {
  location.hash = "#/diagnose";
  setTimeout(() => {
    const el = document.querySelector(".diag-stock-input");
    if (el) {
      el.value = code;
      const btn = document.getElementById("diagnose-only-btn");
      if (btn) btn.click();
    }
  }, 100);
}


// ═══════════════════════════════════════════════════════════
// 买入 / 卖出 弹窗
// ═══════════════════════════════════════════════════════════
function getCurrentHolding(code) {
  // 从内存里找该 code 的 portfolio 记录（如果当前在 portfolio tab）
  if (_myCurrentTab === "portfolio") {
    return _myLastItems.find(it => it.code === code) || null;
  }
  return null;
}

async function openTradeModal(action, code) {
  // 卖出需要查持仓——若当前在自选 tab，先拉一次 portfolio
  let holding = getCurrentHolding(code);
  if (!holding) {
    try {
      const res = await fetch("/api/my/list?type=portfolio");
      const data = await res.json();
      holding = (data.items || []).find(it => it.code === code) || null;
    } catch (_) { /* 没拉到 */ }
  }

  // 卖出但又没有持仓 — 直接报错
  if (action === "sell" && !holding) {
    alert("该股票当前没有持仓，无法卖出");
    return;
  }

  // 现价（自选/持仓共用同一 cache）
  const spot = _myLastSpot[code] || null;

  // 标题 + 隐藏字段
  document.getElementById("my-trade-title").textContent = action === "buy" ? "买入" : "卖出";
  document.getElementById("my-trade-action").value = action;
  document.getElementById("my-trade-code").value = code;
  document.getElementById("my-trade-stock-code").textContent = code;
  document.getElementById("my-trade-stock-name").textContent = spot?.name ? spot.name.trim().replace(/\s+/g, "") : "";

  // 现价行
  const currentEl = document.getElementById("my-trade-current");
  if (spot?.price != null) {
    let chgHtml = "";
    if (spot.change_pct != null) {
      const cls = spot.change_pct > 0 ? "gain" : (spot.change_pct < 0 ? "loss" : "");
      const sign = spot.change_pct > 0 ? "+" : (spot.change_pct < 0 ? "−" : "");
      chgHtml = ` · 今日 <span class="${cls}">${sign}${Math.abs(spot.change_pct).toFixed(2)}%</span>`;
    }
    let posHtml = "";
    if (holding && holding.cost_price && holding.shares) {
      posHtml = ` · 当前持股 <strong>${holding.shares}</strong> · 成本 <strong>¥${holding.cost_price.toFixed(2)}</strong>`;
    }
    currentEl.innerHTML = `现价 <strong>¥${spot.price.toFixed(2)}</strong>${chgHtml}${posHtml}`;
  } else if (holding && holding.cost_price && holding.shares) {
    currentEl.innerHTML = `当前持股 <strong>${holding.shares}</strong> · 成本 <strong>¥${holding.cost_price.toFixed(2)}</strong>`;
  } else {
    currentEl.innerHTML = "";
  }

  // 价格预填现价
  const priceEl = document.getElementById("my-trade-price");
  priceEl.value = spot?.price ? spot.price.toFixed(2) : "";

  // 股数输入 + 最大提示
  const sharesEl = document.getElementById("my-trade-shares");
  const sharesHint = document.getElementById("my-trade-shares-hint");
  sharesEl.value = "";
  if (action === "sell" && holding) {
    sharesHint.textContent = `（最多 ${holding.shares}）`;
    sharesEl.max = holding.shares;
  } else {
    sharesHint.textContent = "";
    sharesEl.removeAttribute("max");
  }

  document.getElementById("my-trade-error").style.display = "none";
  document.getElementById("my-trade-overlay").classList.remove("is-hidden");

  // 立即触发预览
  updateTradePreview(holding);

  setTimeout(() => sharesEl.focus(), 50);
}

function closeTradeModal() {
  document.getElementById("my-trade-overlay").classList.add("is-hidden");
}

function updateTradePreview(holding) {
  const action = document.getElementById("my-trade-action").value;
  const price = parseFloat(document.getElementById("my-trade-price").value);
  const shares = parseInt(document.getElementById("my-trade-shares").value);
  const previewEl = document.getElementById("my-trade-preview");

  if (!price || !shares || price <= 0 || shares <= 0) {
    previewEl.innerHTML = `<div style="color:#9CA3AF">填写价格和股数预览结果</div>`;
    return;
  }

  const fmt2 = n => Number(n).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const amount = price * shares;

  if (action === "buy") {
    let lines = [`<div class="my-trade-preview-row"><span>买入金额</span><strong>¥${fmt2(amount)}</strong></div>`];
    if (holding && holding.cost_price && holding.shares) {
      const newShares = holding.shares + shares;
      const newCost = (holding.cost_price * holding.shares + price * shares) / newShares;
      lines.push(`<div class="my-trade-preview-row"><span>合并后持股</span><strong>${newShares}</strong></div>`);
      lines.push(`<div class="my-trade-preview-row"><span>合并后成本</span><strong>¥${newCost.toFixed(4)}</strong></div>`);
    } else {
      lines.push(`<div class="my-trade-preview-row"><span>新建持仓</span><strong>${shares} 股</strong></div>`);
      lines.push(`<div class="my-trade-preview-row"><span>建仓成本</span><strong>¥${price.toFixed(2)}</strong></div>`);
    }
    previewEl.innerHTML = lines.join("");
  } else {
    if (!holding) { previewEl.innerHTML = ""; return; }
    if (shares > holding.shares) {
      previewEl.innerHTML = `<div style="color:#DC2626">卖出股数超过持股（最多 ${holding.shares}）</div>`;
      return;
    }
    const realized = (price - (holding.cost_price || 0)) * shares;
    const realizedPct = holding.cost_price > 0 ? (price - holding.cost_price) / holding.cost_price * 100 : 0;
    const cls = realized >= 0 ? "gain" : "loss";
    const sign = realized >= 0 ? "+" : "−";
    const remaining = holding.shares - shares;
    let lines = [
      `<div class="my-trade-preview-row"><span>卖出金额</span><strong>¥${fmt2(amount)}</strong></div>`,
      `<div class="my-trade-preview-row"><span>实现盈亏</span><span class="${cls}">${sign}¥${fmt2(Math.abs(realized))} (${sign}${Math.abs(realizedPct).toFixed(2)}%)</span></div>`,
    ];
    if (remaining === 0) {
      lines.push(`<div class="my-trade-preview-row"><span>清仓后</span><strong>持仓记录将删除</strong></div>`);
    } else {
      lines.push(`<div class="my-trade-preview-row"><span>剩余持股</span><strong>${remaining}</strong></div>`);
    }
    previewEl.innerHTML = lines.join("");
  }
}

// 价格/股数变化时实时更新预览
["my-trade-price", "my-trade-shares"].forEach(id => {
  const el = document.getElementById(id);
  if (el) el.addEventListener("input", () => {
    const code = document.getElementById("my-trade-code").value;
    const holding = getCurrentHolding(code) || null;
    updateTradePreview(holding);
  });
});

// 关闭事件
document.getElementById("my-trade-close").addEventListener("click", closeTradeModal);
document.getElementById("my-trade-cancel").addEventListener("click", closeTradeModal);
document.getElementById("my-trade-overlay").addEventListener("click", e => {
  if (e.target.id === "my-trade-overlay") closeTradeModal();
});

// 提交
document.getElementById("my-trade-submit").addEventListener("click", async () => {
  const action = document.getElementById("my-trade-action").value;
  const code = document.getElementById("my-trade-code").value;
  const price = parseFloat(document.getElementById("my-trade-price").value);
  const shares = parseInt(document.getElementById("my-trade-shares").value);
  const errEl = document.getElementById("my-trade-error");

  if (!price || price <= 0 || !shares || shares <= 0) {
    errEl.textContent = "价格和股数必须 > 0";
    errEl.style.display = "block";
    return;
  }

  try {
    const res = await fetch("/api/my/trade", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ code, action, price, shares }),
    });
    if (!res.ok) {
      const data = await res.json().catch(() => ({}));
      throw new Error(data.detail || `HTTP ${res.status}`);
    }
    const result = await res.json();

    closeTradeModal();
    // 提示
    if (action === "sell") {
      const pnl = result.realized_pnl;
      const sign = pnl >= 0 ? "+" : "−";
      const msg = result.closed
        ? `清仓完成 · 实现盈亏 ${sign}¥${Math.abs(pnl).toFixed(2)}`
        : `卖出完成 · 实现盈亏 ${sign}¥${Math.abs(pnl).toFixed(2)}`;
      showToast(msg, pnl >= 0 ? "gain" : "loss");
    } else {
      showToast("买入完成", "neutral");
    }

    // 操作完无论从哪 tab 触发都自动切到持仓 tab 查看结果
    if (_myCurrentTab !== "portfolio") {
      switchMyTab("portfolio");
    } else {
      loadMyList("portfolio");
    }
  } catch (e) {
    errEl.textContent = "操作失败：" + e.message;
    errEl.style.display = "block";
  }
});

// 简易 toast
function showToast(msg, tone = "neutral") {
  let toast = document.getElementById("my-toast");
  if (!toast) {
    toast = document.createElement("div");
    toast.id = "my-toast";
    toast.className = "my-toast";
    document.body.appendChild(toast);
  }
  toast.textContent = msg;
  toast.className = `my-toast tone-${tone} show`;
  clearTimeout(showToast._t);
  showToast._t = setTimeout(() => { toast.className = "my-toast"; }, 3000);
}


// ═══════════════════════════════════════════════════════════
// 交易流水弹窗（事实层 — 与 holdings 快照分离）
//   - 拉取该 code 全部流水 + 重放预览状态
//   - "补录历史"只插流水，不动 holdings
//   - "从流水重算"按时间顺序覆盖 holdings 的成本/股数/已实现
// ═══════════════════════════════════════════════════════════
async function openTxModal(code) {
  document.getElementById("my-tx-code").value = code;
  const spot = _myLastSpot[code] || null;
  const name = spot?.name ? spot.name.trim().replace(/\s+/g, "") : "";
  document.getElementById("my-tx-stock").textContent = name ? `${code} · ${name}` : code;

  // 默认日期 = 今天
  const today = new Date().toISOString().slice(0, 10);
  document.getElementById("my-tx-form-date").value = today;
  document.getElementById("my-tx-form-action").value = "buy";
  document.getElementById("my-tx-form-price").value = spot?.price ? spot.price.toFixed(2) : "";
  document.getElementById("my-tx-form-shares").value = "";
  document.getElementById("my-tx-form-notes").value = "";
  document.getElementById("my-tx-form-error").style.display = "none";
  // 收起补录区，并同步 aria-expanded
  const addEl = document.getElementById("my-tx-add");
  addEl.classList.remove("is-open");
  document.getElementById("my-tx-add-toggle").setAttribute("aria-expanded", "false");

  document.getElementById("my-tx-overlay").classList.remove("is-hidden");
  await reloadTxList(code);
}

function closeTxModal() {
  document.getElementById("my-tx-overlay").classList.add("is-hidden");
}

async function reloadTxList(code) {
  const tbody = document.getElementById("my-tx-tbody");
  const stateEl = document.getElementById("my-tx-state");
  tbody.innerHTML = `<tr><td colspan="6" class="my-tx-empty">加载中…</td></tr>`;
  stateEl.innerHTML = "";

  try {
    const res = await fetch(`/api/my/transactions?code=${encodeURIComponent(code)}`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    const items = data.items || [];
    const replay = data.replay || {};

    if (items.length === 0) {
      tbody.innerHTML = `<tr><td colspan="6" class="my-tx-empty">暂无流水 — 在下方"补录历史"添加</td></tr>`;
    } else {
      tbody.innerHTML = items.map(tx => {
        const isBuy = tx.action === "buy";
        const actCls = isBuy ? "my-tx-buy" : "my-tx-sell";
        const actLabel = isBuy ? "买" : "卖";
        const notes = tx.notes ? escapeHtml(tx.notes) : "";
        return `
          <tr>
            <td>${tx.trade_date || ""}</td>
            <td class="${actCls}">${actLabel}</td>
            <td>¥${Number(tx.price).toFixed(2)}</td>
            <td>${tx.shares}</td>
            <td>${notes}</td>
            <td><button class="my-tx-del-btn" data-tx-id="${tx.id}" title="删除该笔流水">×</button></td>
          </tr>
        `;
      }).join("");
    }

    // 重放预览
    const realized = replay.realized_pnl || 0;
    const realizedCls = realized >= 0 ? "gain" : "loss";
    const realizedSign = realized >= 0 ? "+" : "−";
    const costStr = replay.cost_price != null ? `¥${Number(replay.cost_price).toFixed(4)}` : "—";
    stateEl.innerHTML = `
      <span>共 <strong>${replay.tx_count || 0}</strong> 笔流水</span>
      <span>持股 <strong>${replay.shares || 0}</strong></span>
      <span>成本 <strong>${costStr}</strong></span>
      <span>已实现 <span class="${realizedCls}">${realizedSign}¥${Math.abs(realized).toFixed(2)}</span></span>
    `;
  } catch (e) {
    tbody.innerHTML = `<tr><td colspan="6" class="my-tx-empty">加载失败：${escapeHtml(e.message)}</td></tr>`;
  }
}

async function submitTxAdd() {
  const code = document.getElementById("my-tx-code").value;
  const trade_date = document.getElementById("my-tx-form-date").value;
  const action = document.getElementById("my-tx-form-action").value;
  const price = parseFloat(document.getElementById("my-tx-form-price").value);
  const shares = parseInt(document.getElementById("my-tx-form-shares").value);
  const notes = document.getElementById("my-tx-form-notes").value.trim() || null;
  const errEl = document.getElementById("my-tx-form-error");

  if (!trade_date) {
    errEl.textContent = "请选日期";
    errEl.style.display = "block";
    return;
  }
  if (!price || price <= 0 || !shares || shares <= 0) {
    errEl.textContent = "价格和股数必须 > 0";
    errEl.style.display = "block";
    return;
  }

  try {
    const res = await fetch("/api/my/transactions", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ code, action, price, shares, trade_date, notes }),
    });
    if (!res.ok) {
      const data = await res.json().catch(() => ({}));
      throw new Error(data.detail || `HTTP ${res.status}`);
    }
    // 重置表单（保留日期方便连续录）
    document.getElementById("my-tx-form-price").value = "";
    document.getElementById("my-tx-form-shares").value = "";
    document.getElementById("my-tx-form-notes").value = "";
    errEl.style.display = "none";
    await reloadTxList(code);
  } catch (e) {
    errEl.textContent = "补录失败：" + e.message;
    errEl.style.display = "block";
  }
}

async function deleteTx(txId) {
  if (!confirm("删除这笔流水？删除后请记得重算。")) return;
  const code = document.getElementById("my-tx-code").value;
  try {
    const res = await fetch(`/api/my/transactions/${txId}`, { method: "DELETE" });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    await reloadTxList(code);
  } catch (e) {
    alert("删除失败：" + e.message);
  }
}

async function recalcFromTx() {
  const code = document.getElementById("my-tx-code").value;
  if (!confirm("将按流水重算并覆盖当前持仓的成本/持股/已实现盈亏。继续？")) return;
  try {
    const res = await fetch(`/api/my/transactions/recalc?code=${encodeURIComponent(code)}`, {
      method: "POST",
    });
    if (!res.ok) {
      const data = await res.json().catch(() => ({}));
      throw new Error(data.detail || `HTTP ${res.status}`);
    }
    const result = await res.json();
    const labels = { created: "已建仓", updated: "已更新", closed: "已清仓", noop: "无变化" };
    showToast(`重算完成 · ${labels[result.action] || result.action}`, "neutral");
    closeTxModal();
    if (_myCurrentTab !== "portfolio") switchMyTab("portfolio");
    else loadMyList("portfolio");
  } catch (e) {
    alert("重算失败：" + e.message);
  }
}

// 绑定事件（一次性，DOMContentLoaded 时模块已加载完）
document.getElementById("my-tx-close").addEventListener("click", closeTxModal);
document.getElementById("my-tx-cancel").addEventListener("click", closeTxModal);
document.getElementById("my-tx-overlay").addEventListener("click", e => {
  if (e.target.id === "my-tx-overlay") closeTxModal();
});
document.getElementById("my-tx-form-submit").addEventListener("click", submitTxAdd);
document.getElementById("my-tx-recalc").addEventListener("click", recalcFromTx);
// 补录区平滑展开/收起 — toggle is-open class，CSS grid-template-rows 过渡接管动画
document.getElementById("my-tx-add-toggle").addEventListener("click", () => {
  const addEl = document.getElementById("my-tx-add");
  const isOpen = addEl.classList.toggle("is-open");
  document.getElementById("my-tx-add-toggle").setAttribute("aria-expanded", String(isOpen));
  // 展开后把日期 input 滚动到可见
  if (isOpen) {
    setTimeout(() => {
      document.getElementById("my-tx-form-date").scrollIntoView({ behavior: "smooth", block: "nearest" });
    }, 320);
  }
});
// 列表内删除按钮（委托）
document.getElementById("my-tx-tbody").addEventListener("click", e => {
  const btn = e.target.closest("[data-tx-id]");
  if (btn) deleteTx(parseInt(btn.dataset.txId));
});


// ═══════════════════════════════════════════════════════════
// 复盘页
// ═══════════════════════════════════════════════════════════
function fmtDateLabel(d) {
  if (!d) return "";
  const m = d.match(/^(\d{4})-(\d{2})-(\d{2})$/);
  if (!m) return d;
  const [_, y, mo, day] = m;
  const wkNames = ["日","一","二","三","四","五","六"];
  const dt = new Date(Number(y), Number(mo) - 1, Number(day));
  return `${mo}-${day} 周${wkNames[dt.getDay()]}`;
}

async function loadReviewDates() {
  try {
    const res = await fetch("/api/dashboard/dates");
    const data = await res.json();
    _reviewAvailableDates = data.dates || [];
    renderReviewDateSelect();
  } catch (e) {
    // 静默 — 即使日期列表挂了，仍允许加载今日
    _reviewAvailableDates = [];
  }
}

function renderReviewDateSelect() {
  const sel = document.getElementById("review-date-select");
  if (!sel) return;
  if (_reviewAvailableDates.length === 0) {
    sel.innerHTML = `<option value="">最近交易日</option>`;
    return;
  }
  const current = _reviewCurrentDate || _reviewAvailableDates[0];
  sel.innerHTML = _reviewAvailableDates.map((d, idx) => {
    const label = fmtDateLabel(d) + (idx === 0 ? "（最新）" : "");
    return `<option value="${d}" ${d === current ? "selected" : ""}>${label}</option>`;
  }).join("");

  // 上/下箭头可用性
  const idx = _reviewAvailableDates.indexOf(current);
  document.getElementById("review-prev-btn").disabled = (idx === _reviewAvailableDates.length - 1 || idx === -1);
  document.getElementById("review-next-btn").disabled = (idx <= 0);
}

async function loadReview(date = null, force = false) {
  if (_reviewLoading) return;
  _reviewLoading = true;
  const contentEl = document.getElementById("review-content");
  contentEl.innerHTML = `<div style="text-align:center;padding:50px;color:#9CA3AF">${force ? "正在强制刷新…" : "加载中…"}</div>`;

  try {
    const qs = new URLSearchParams();
    if (date) qs.set("date", date);
    if (force) qs.set("force", "true");
    const url = `/api/dashboard?${qs.toString()}`;
    const res = await fetch(url);
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.detail || `HTTP ${res.status}`);
    }
    const data = await res.json();
    _reviewCurrentDate = data.date;
    renderReview(data);
    // 若刚拉到新日期，刷新可选日期列表
    if (force || !_reviewAvailableDates.includes(data.date)) {
      loadReviewDates();
    } else {
      renderReviewDateSelect();
    }
  } catch (e) {
    contentEl.innerHTML = `<div style="text-align:center;padding:50px;color:#DC2626">加载失败：${e.message}</div>`;
  } finally {
    _reviewLoading = false;
  }
}

function renderReview(data) {
  const p = data.payload || {};
  const contentEl = document.getElementById("review-content");

  const fmtNum = (n, digits = 2) => (n == null) ? "—" :
    Number(n).toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits });
  const pctClass = v => v == null ? "" : (v > 0 ? "gain" : (v < 0 ? "loss" : ""));
  const sign     = v => v == null ? "" : (v > 0 ? "+" : (v < 0 ? "−" : ""));
  const pct      = v => v == null ? "—" : `${sign(v)}${Math.abs(v).toFixed(2)}%`;

  const indicesEmpty = !p.indices || p.indices.length === 0;
  const indicesHtml = indicesEmpty
    ? `<div class="review-empty-cell">${fvBadge("Sina 指数接口失败或被限速，请稍后强制刷新", "error", "三大指数缺失")}</div>`
    : (p.indices || []).map(i => `
    <div class="review-index-card">
      <div class="review-index-name">${escapeHtml(i.name || i.code)}</div>
      <div class="review-index-price" ${i.price != null ? `data-countup="${i.price}" data-format="plain"` : ""}>${fmtNum(i.price, 2)}</div>
      <div class="review-index-change ${pctClass(i.change_pct)}" ${i.change_pct != null ? `data-countup="${i.change_pct}" data-format="pct"` : ""}>${pct(i.change_pct)}</div>
    </div>
  `).join("");

  const b = p.breadth || {};
  const breadthEmpty = !Object.keys(b).length || (b.up == null && b.down == null);
  const breadthHtml = breadthEmpty
    ? `<div class="review-meta-row">${fvBadge("akshare stock_market_activity_legu 接口失败", "error", "涨跌家数缺失")}</div>`
    : `
    <div class="review-meta-row">
      <div class="review-meta-group">上涨 <strong class="gain">${b.up ?? "—"}</strong></div>
      <div class="review-meta-group">下跌 <strong class="loss">${b.down ?? "—"}</strong></div>
      <div class="review-meta-group">平 <strong>${b.flat ?? "—"}</strong></div>
      <div class="review-meta-group">涨停 <strong class="gain">${b.limit_up ?? "—"}</strong>（真 ${b.real_limit_up ?? "—"}）</div>
      <div class="review-meta-group">跌停 <strong class="loss">${b.limit_down ?? "—"}</strong>（真 ${b.real_limit_down ?? "—"}）</div>
      <div class="review-meta-group">活跃度 <strong>${b.activity ?? "—"}</strong></div>
    </div>
  `;

  // 情绪温度（连板高度 + 炸板率）
  const zt = p.zt_pool || {};
  const zb = p.zb_pool || {};
  const blowRateNum = zb.blow_rate;
  const blowRateCls = blowRateNum == null ? "" : (blowRateNum > 40 ? "loss" : (blowRateNum < 20 ? "gain" : ""));
  const blowRateTxt = blowRateNum == null ? "—" : `${blowRateNum.toFixed(1)}%`;
  const streakBadgesHtml = (zt.streak_top || []).slice(0, 3).map(s =>
    `<span class="review-streak-tag">${s.streak} 板 · ${escapeHtml(s.name || s.code || "")}</span>`
  ).join("");
  const emotionHtml = `
    <div class="review-meta-row">
      <div class="review-meta-group">连板高度 <strong>${zt.max_streak ?? "—"} 板</strong></div>
      <div class="review-meta-group">炸板 <strong class="${blowRateCls}">${zb.count ?? "—"} 只</strong>（率 <strong class="${blowRateCls}">${blowRateTxt}</strong>）</div>
      ${streakBadgesHtml ? `<div class="review-meta-group" style="flex:1;gap:6px">${streakBadgesHtml}</div>` : ""}
    </div>
  `;

  const n = p.north_flow || {};
  const northHtml = n.discontinued
    ? `<div class="review-meta-row" style="color:#9CA3AF;font-size:12px"><div class="review-meta-group">${escapeHtml(n.note || "北向日净流入数据已停发")}</div></div>`
    : `
    <div class="review-meta-row">
      <div class="review-meta-group">北向沪 <strong class="${pctClass(n.shgt_net)}">${fmtNum(n.shgt_net, 2)} 亿</strong></div>
      <div class="review-meta-group">北向深 <strong class="${pctClass(n.szgt_net)}">${fmtNum(n.szgt_net, 2)} 亿</strong></div>
      <div class="review-meta-group">合计 <strong class="${pctClass(n.total_net)}">${fmtNum(n.total_net, 2)} 亿</strong></div>
    </div>
  `;

  // 大盘综合 section（指数 + 涨跌 + 北向）
  const marketSection = `
    <div class="review-section">
      <div class="review-section-head">
        <div class="review-section-title">大盘综合</div>
        <div class="review-section-meta">数据 <strong>${b.stat_date || data.date}</strong> · 每个交易日 15:00 后定终</div>
      </div>
      <div class="review-indices">${indicesHtml}</div>
      ${breadthHtml}
      ${emotionHtml}
      ${northHtml}
    </div>
  `;

  // 板块
  const sectorRow = s => `
    <div class="review-row">
      <span class="review-row-name">${escapeHtml(s.name || "—")}</span>
      <span class="review-row-change ${pctClass(s.change_pct)}">${pct(s.change_pct)}</span>
      <span class="review-row-extra">净流入 ${fmtNum(s.net_flow, 2)} 亿</span>
      <span class="review-row-extra">领涨 ${escapeHtml(s.leader || "—")} ${pct(s.leader_chg)}</span>
    </div>
  `;
  const sec = p.sectors || {};
  const sectorsEmpty = (!sec.top_up || sec.top_up.length === 0) && (!sec.top_down || sec.top_down.length === 0);
  const sectorsSection = `
    <div class="review-section">
      <div class="review-section-head">
        <div class="review-section-title">板块强弱（涨跌前 5）</div>
        <div class="review-section-meta">数据 <strong>${sec.as_of || data.date}</strong> · 同花顺行业口径 · 每个交易日 15:00 后定终</div>
      </div>
      ${sectorsEmpty
        ? `<div class="review-empty-cell">${fvBadge("同花顺行业接口失败，建议稍后强制刷新", "error", "板块数据缺失")}</div>`
        : `<div class="review-sub-head">涨幅前 5</div>
           <div class="review-row-list">${(sec.top_up || []).map(sectorRow).join("")}</div>
           <div class="review-sub-head" style="margin-top:14px">跌幅前 5</div>
           <div class="review-row-list">${(sec.top_down || []).map(sectorRow).join("")}</div>`
      }
    </div>
  `;

  // 板块全景：资金流向 + 涨停集中度
  const sectorRowFlow = s => `
    <div class="review-row">
      <span class="review-row-name">${escapeHtml(s.name || "—")}</span>
      <span class="review-row-change ${pctClass(s.change_pct)}">${pct(s.change_pct)}</span>
      <span class="review-row-extra ${(s.net_flow ?? 0) >= 0 ? "gain" : "loss"}" style="font-weight:600">
        ${(s.net_flow ?? 0) >= 0 ? "+" : "−"}${Math.abs(s.net_flow || 0).toFixed(2)} 亿
      </span>
      <span class="review-row-extra">领涨 ${escapeHtml(s.leader || "—")} ${pct(s.leader_chg)}</span>
    </div>
  `;
  const ztOv = p.zt_pool || {};
  const industryZtRow = x => `
    <div class="review-row" style="grid-template-columns:1fr auto">
      <span class="review-row-name">${escapeHtml(x.industry)}</span>
      <span class="review-row-change gain"><strong>${x.zt_count}</strong> 个涨停</span>
    </div>
  `;
  const hasFlowData = (sec.by_flow_up?.length || 0) > 0;
  const hasZtData   = (ztOv.industry_zt?.length || 0) > 0;
  const overviewSection = (hasFlowData || hasZtData) ? `
    <div class="review-section">
      <div class="review-section-head">
        <div class="review-section-title">板块全景</div>
        <div class="review-section-meta">资金流向 + 涨停集中度 · 同花顺行业口径 · 数据 <strong>${sec.as_of || data.date}</strong></div>
      </div>
      ${hasFlowData ? `
        <div class="review-sub-head">主力资金净流入 top 5</div>
        <div class="review-row-list">${(sec.by_flow_up || []).map(sectorRowFlow).join("")}</div>
        <div class="review-sub-head" style="margin-top:14px">主力资金净流出 top 5</div>
        <div class="review-row-list">${(sec.by_flow_down || []).map(sectorRowFlow).join("")}</div>
      ` : ""}
      ${hasZtData ? `
        <div class="review-sub-head" style="margin-top:14px">涨停最集中的行业（top 10）</div>
        <div class="review-row-list">${(ztOv.industry_zt || []).map(industryZtRow).join("")}</div>
      ` : ""}
    </div>
  ` : "";

  // 龙虎榜
  const lhb = p.lhb || {};
  const lhbRow = x => {
    const nb = x.net_buy || 0;
    const inBillion = nb / 1e8;
    return `
      <div class="review-row">
        <span class="review-row-name">
          ${escapeHtml(x.code || "")}
          <span style="color:#6B7280;font-weight:500;margin-left:6px">${escapeHtml(x.name || "")}</span>
          ${marketBadgeHtml(x.code)}
        </span>
        <span class="review-row-change ${pctClass(x.change_pct)}">${pct(x.change_pct)}</span>
        <span class="review-row-extra ${inBillion >= 0 ? "gain" : "loss"}" style="font-weight:600">净买 ${(inBillion >= 0 ? "+" : "−")}${Math.abs(inBillion).toFixed(2)}亿</span>
        <span class="review-row-extra">${escapeHtml(x.annotation || "")}</span>
      </div>
    `;
  };
  const lhbSection = `
    <div class="review-section">
      <div class="review-section-head">
        <div class="review-section-title">龙虎榜热点（按净买额 top 5）</div>
        <div class="review-section-meta">数据 <strong>${lhb.as_of || data.date}</strong> · 共 <strong>${lhb.count || 0}</strong> 只上榜 · T+0 17:30 后定终</div>
      </div>
      ${(lhb.top && lhb.top.length > 0)
        ? `<div class="review-row-list">${lhb.top.map(lhbRow).join("")}</div>`
        : `<div class="review-empty-cell">${fvBadge("akshare stock_lhb_detail_em 可能失败，或当日盘后 17:30 前数据未发，亦或当日无上榜", "info", "今日暂无龙虎榜数据")}</div>`
      }
    </div>
  `;

  // 我的异动
  const mv = p.my_movers || {};
  const moverRow = m => `
    <div class="review-row">
      <span class="review-row-name">
        ${m.code}
        <span style="color:#6B7280;font-weight:500;margin-left:8px">${escapeHtml(m.name || "")}</span>
        ${marketBadgeHtml(m.code)}
        ${m.industry ? `<span class="my-item-industry" style="margin-left:6px">${escapeHtml(shortIndustry(m.industry))}</span>` : ""}
        ${m.is_held ? `<span class="my-item-badge-held" style="margin-left:6px">持仓</span>` : ""}
      </span>
      <span class="review-row-change ${pctClass(m.change_pct)}">${pct(m.change_pct)}</span>
      <span class="review-row-extra">¥${fmtNum(m.price, 3)}</span>
      <span></span>
    </div>
  `;
  const moversSection = `
    <div class="review-section">
      <div class="review-section-head">
        <div class="review-section-title">我的自选 / 持仓 今日异动</div>
        <div class="review-section-meta">数据 <strong>${mv.as_of || data.date}</strong> · 每个交易日 15:00 后定终</div>
      </div>
      ${(mv.items || []).length === 0
        ? `<div style="text-align:center;padding:20px;color:#9CA3AF;font-size:13px">还没有自选 / 持仓——去「我的」加几只</div>`
        : `<div class="review-row-list">${mv.items.map(moverRow).join("")}</div>`
      }
    </div>
  `;

  // AI 总结：已缓存则直接展示；未生成则给"生成"按钮 + 自动触发
  const hasAi = !!data.ai_summary;
  const aiSection = `
    <div class="review-section">
      <div class="review-section-head">
        <div class="review-section-title">AI 一句话总结</div>
        <div class="review-section-meta">DeepSeek · 每日生成一次后缓存 · 不构成投资建议</div>
      </div>
      <div class="review-ai" id="review-ai-text">
        ${hasAi
          ? escapeHtml(data.ai_summary)
          : `<span class="review-ai-placeholder">正在请 AI 总结…</span>`}
      </div>
      ${hasAi ? `<button class="my-btn-secondary" id="review-ai-regen" style="margin-top:10px">重新生成</button>` : ""}
    </div>
  `;

  // 顶部 hint：是否刚拉新 / 数据时间
  const updatedDt = data.updated_at ? new Date(data.updated_at * 1000) : null;
  const updatedStr = updatedDt ? updatedDt.toLocaleString("zh-CN") : "—";
  const topHint = `
    <div style="font-size:12px;color:#9CA3AF;margin-bottom:-8px">
      数据时间 <strong style="color:#6B7280">${updatedStr}</strong>
      ${data.fetched_now ? `<span style="color:#EA580C;margin-left:8px">· 刚刷新</span>` : ` · 缓存`}
    </div>
  `;

  contentEl.innerHTML = topHint + marketSection + sectorsSection + overviewSection + lhbSection + moversSection + aiSection;

  // ── 上涨语义动画：section stagger fade-up + 指数/涨幅 count-up + 正涨幅胶囊弹 ──
  staggerFadeUp(contentEl.querySelectorAll(".review-section"));
  animateAllCountUps(contentEl);
  bouncePositiveChips(contentEl);

  // AI 总结自动触发（未缓存时）
  if (!hasAi) {
    requestReviewAi(data.date, false);
  }
}

async function requestReviewAi(date, force) {
  const textEl = document.getElementById("review-ai-text");
  if (!textEl) return;
  if (force) textEl.innerHTML = `<span class="review-ai-placeholder">正在请 AI 重新总结…</span>`;
  try {
    const url = `/api/dashboard/${encodeURIComponent(date)}/ai${force ? "?force=true" : ""}`;
    const res = await fetch(url, { method: "POST" });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    if (data.summary) {
      textEl.textContent = data.summary;
      // 若是首次生成，给一个「重新生成」按钮
      const sec = textEl.parentElement;
      if (sec && !sec.querySelector("#review-ai-regen")) {
        const btn = document.createElement("button");
        btn.id = "review-ai-regen";
        btn.className = "my-btn-secondary";
        btn.style.marginTop = "10px";
        btn.textContent = "重新生成";
        sec.appendChild(btn);
      }
    } else if (data.error) {
      textEl.innerHTML = `${fvBadge(data.error, "error", "AI 总结失败")} <span style="color:var(--text-3);font-size:12px">${escapeHtml(data.error)}</span>`;
    }
  } catch (e) {
    textEl.innerHTML = `${fvBadge(e.message, "error", "AI 总结失败")} <span style="color:var(--text-3);font-size:12px">${escapeHtml(e.message)}</span>`;
  }
}

// ── 事件 ──
document.getElementById("view-review").addEventListener("click", e => {
  if (e.target.closest("#review-refresh-btn")) {
    e.preventDefault();
    loadReview(_reviewCurrentDate, true);
    return;
  }
  if (e.target.closest("#review-prev-btn")) {
    e.preventDefault();
    const idx = _reviewAvailableDates.indexOf(_reviewCurrentDate);
    if (idx !== -1 && idx < _reviewAvailableDates.length - 1) {
      loadReview(_reviewAvailableDates[idx + 1]);
    }
    return;
  }
  if (e.target.closest("#review-next-btn")) {
    e.preventDefault();
    const idx = _reviewAvailableDates.indexOf(_reviewCurrentDate);
    if (idx > 0) {
      loadReview(_reviewAvailableDates[idx - 1]);
    }
    return;
  }
  if (e.target.closest("#review-ai-regen")) {
    e.preventDefault();
    requestReviewAi(_reviewCurrentDate, true);
    return;
  }
});

document.getElementById("review-date-select").addEventListener("change", e => {
  loadReview(e.target.value);
});


// ═══════════════════════════════════════════════════════════
// 背景装饰：点阵 + 涟漪
// 涟漪每轮循环结束随机换位置（GPU 合成，零 layout）
// ═══════════════════════════════════════════════════════════
(function setupRipples() {
  const ripples = document.querySelectorAll(".ripple");
  if (!ripples.length) return;

  ripples.forEach(r => {
    function place() {
      // 避开边缘 10% 以防涟漪扩散时只能看到一角
      r.style.left = `${10 + Math.random() * 80}%`;
      r.style.top  = `${10 + Math.random() * 80}%`;
    }
    place();
    r.addEventListener("animationiteration", e => {
      if (e.target === r && e.animationName === "ripple-spread") {
        place();
      }
    });
  });
})();


// ═══════════════════════════════════════════════════════════
// 「上涨语义」动画工具
// 1) animateCountUp(el)   ：把 [data-countup] 上的目标值从 0 滚到终值
// 2) staggerFadeUp(els)   ：列表元素 12px 下方 + 透明 stagger 入场
// 3) bouncePositive(el)   ：正涨幅胶囊轻微 bounce（仅 .gain）
// ═══════════════════════════════════════════════════════════
function _fmtCountUp(v, fmt) {
  if (fmt === "price") {
    // 单股价格保留 3 位（ETF 常用 3 位）
    return "¥" + Math.abs(v).toLocaleString("en-US", { minimumFractionDigits: 3, maximumFractionDigits: 3 });
  }
  if (fmt === "currency") {
    return "¥" + Math.abs(v).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }
  if (fmt === "currency_signed") {
    const s = v >= 0 ? "+" : "−";
    return s + "¥" + Math.abs(v).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }
  if (fmt === "pct") {
    const s = v > 0 ? "+" : (v < 0 ? "−" : "");
    return s + Math.abs(v).toFixed(2) + "%";
  }
  if (fmt === "pct_abs") {
    return Math.abs(v).toFixed(2) + "%";
  }
  if (fmt === "int") {
    return Math.round(v).toLocaleString("en-US");
  }
  return v.toFixed(2);
}

function animateCountUp(el) {
  if (typeof gsap === "undefined") return;
  if (el.classList.contains("skel")) return;
  if (el.dataset.countupDone === "1") return;
  const target = parseFloat(el.dataset.countup);
  if (isNaN(target)) return;
  const fmt = el.dataset.format || "plain";

  // 立即同步设到 0，避免首帧闪一下终值
  el.textContent = _fmtCountUp(0, fmt);

  const obj = { v: 0 };
  gsap.to(obj, {
    v: target,
    duration: 0.9,
    ease: "power2.out",
    onUpdate: () => {
      el.textContent = _fmtCountUp(obj.v, fmt);
    },
    onComplete: () => {
      el.dataset.countupDone = "1";
    },
  });
}

function animateAllCountUps(container) {
  if (!container) return;
  container.querySelectorAll("[data-countup]").forEach(animateCountUp);
}

function staggerFadeUp(elements) {
  if (typeof gsap === "undefined" || !elements || !elements.length) return;
  gsap.from(elements, {
    opacity: 0,
    y: 12,
    duration: 0.5,
    ease: "power2.out",
    stagger: 0.06,
  });
}

function bouncePositiveChips(container) {
  if (typeof gsap === "undefined" || !container) return;
  // 仅对涨幅 > 0 的胶囊轻微 bounce
  container.querySelectorAll(".my-item-change.gain, .review-row-change.gain, .review-index-change.gain").forEach(el => {
    gsap.from(el, { scale: 0.94, duration: 0.32, ease: "back.out(2.2)" });
  });
}


// ═══════════════════════════════════════════════════════════
// 风险预警 Inbox
// 进入「我的」页时调一次 /api/my/risks（后端每日缓存）
// 有命中 → 顶部 banner；点详情打开 modal
// ═══════════════════════════════════════════════════════════
let _riskCache = null;
const _RISK_DISMISS_KEY = "ggi:risk-dismiss-date";

const _RISK_KIND_LABEL = {
  release:      "解禁",
  forecast:     "业绩预警",
  reduction:    "减持",
  goodwill:     "商誉风险",
  fund_outflow: "资金流出",
};

function _todayStr() {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,"0")}-${String(d.getDate()).padStart(2,"0")}`;
}

function _isRiskDismissedToday() {
  return localStorage.getItem(_RISK_DISMISS_KEY) === _todayStr();
}

async function loadMyRisks(force = false) {
  const banner = document.getElementById("risk-banner");
  if (!banner) return;
  try {
    const url = "/api/my/risks" + (force ? "?force=true" : "");
    const res = await fetch(url);
    if (!res.ok) {
      _setMyDataStatus("risks", "error", `HTTP ${res.status}：风险扫描失败，无法识别解禁/预警/减持`);
      return;
    }
    const data = await res.json();
    _setMyDataStatus("risks", "success");
    _riskCache = data;
    renderRiskBanner(data);
  } catch (e) {
    _setMyDataStatus("risks", "error", `风险扫描失败：${e.message}`);
  }
}

function renderRiskBanner(data) {
  const banner = document.getElementById("risk-banner");
  const count = data?.summary?.total || 0;
  // 当日用户已点 X 关闭 → 不再显示（明日重新出现）
  if (!count || _isRiskDismissedToday()) {
    banner.classList.add("is-hidden");
    return;
  }
  banner.classList.remove("is-hidden");
  document.getElementById("risk-banner-count").textContent = count;
  const b = data.summary.by_kind || {};
  const parts = [];
  if (b.release)      parts.push(`解禁 ${b.release}`);
  if (b.forecast)     parts.push(`业绩预警 ${b.forecast}`);
  if (b.reduction)    parts.push(`减持 ${b.reduction}`);
  if (b.goodwill)     parts.push(`商誉 ${b.goodwill}`);
  if (b.fund_outflow) parts.push(`资金流出 ${b.fund_outflow}`);
  document.getElementById("risk-banner-detail").textContent = parts.length ? `（${parts.join(" · ")}）` : "";
}

function renderRiskModalList(data) {
  const listEl = document.getElementById("risk-modal-list");
  const items = data?.items || [];
  if (!items.length) {
    listEl.innerHTML = `<div style="text-align:center;padding:40px;color:#9CA3AF">未发现风险信号</div>`;
    return;
  }

  const fmt0 = n => n == null ? "—" : Number(n).toLocaleString("en-US", { maximumFractionDigits: 0 });
  const rows = items.map(it => {
    const kind = it.kind;
    const tag = _RISK_KIND_LABEL[kind] || kind;
    let meta = "";
    if (kind === "release") {
      const mv = it.market_value != null ? `${(it.market_value / 1e8).toFixed(2)} 亿` : "—";
      const ratio = it.ratio != null ? `${(it.ratio * 100).toFixed(2)}%` : "—";
      meta = `${escapeHtml(it.type || "")} · 解禁市值 <strong>${mv}</strong> · 占流通 <strong>${ratio}</strong>`;
    } else if (kind === "forecast") {
      const ch = it.change != null ? `${it.change > 0 ? "+" : ""}${it.change.toFixed(2)}%` : "";
      const reason = it.reason ? ` · ${escapeHtml(String(it.reason).slice(0, 60))}` : "";
      meta = `<strong style="color:#DC2626">${escapeHtml(it.type || "")}</strong> ${ch}${reason}`;
    } else if (kind === "reduction") {
      const amt = it.amount != null ? `约 ${fmt0(it.amount / 1e4)} 万元` : "";
      meta = `${escapeHtml(it.holder || "")}（${escapeHtml(it.title || "")}）减持 ${fmt0(it.shares)} 股 · ${amt}`;
    } else if (kind === "goodwill") {
      const ratioStr = it.ratio != null ? `${(it.ratio * 100).toFixed(1)}%` : "—";
      const gw = it.goodwill != null ? `${(it.goodwill / 1e8).toFixed(2)} 亿` : "—";
      meta = `商誉 / 归母净资产 = <strong style="color:#DC2626">${ratioStr}</strong> · 商誉 ${gw} · 报告期 ${escapeHtml(it.report || "")}`;
    } else if (kind === "fund_outflow") {
      const total = it.total_wan != null ? fmt0(Math.abs(it.total_wan)) : "—";
      const avg   = it.avg_wan   != null ? fmt0(Math.abs(it.avg_wan))   : "—";
      meta = `主力近 <strong>${it.days}</strong> 日累计净流出 <strong style="color:#2563EB">${total} 万元</strong> · 日均 ${avg} 万元`;
    }
    return `
      <div class="risk-row">
        <div class="risk-kind-tag ${kind}">${tag}</div>
        <div class="risk-row-body">
          <div class="risk-row-head">${escapeHtml(it.name || "")}<span class="code">${it.code}</span></div>
          <div class="risk-row-meta">${meta}</div>
        </div>
        <div class="risk-row-date">${it.date || it.pub_date || ""}</div>
      </div>
    `;
  }).join("");
  listEl.innerHTML = rows;
}

// banner 点击 / modal 控制
document.getElementById("risk-banner-expand")?.addEventListener("click", () => {
  renderRiskModalList(_riskCache);
  document.getElementById("risk-modal-overlay").classList.remove("is-hidden");
});
// banner 关闭按钮：当日不再显示（明日恢复）
document.getElementById("risk-banner-dismiss")?.addEventListener("click", () => {
  localStorage.setItem(_RISK_DISMISS_KEY, _todayStr());
  document.getElementById("risk-banner").classList.add("is-hidden");
});
document.getElementById("risk-modal-close")?.addEventListener("click", () => {
  document.getElementById("risk-modal-overlay").classList.add("is-hidden");
});
document.getElementById("risk-modal-cancel")?.addEventListener("click", () => {
  document.getElementById("risk-modal-overlay").classList.add("is-hidden");
});
document.getElementById("risk-modal-overlay")?.addEventListener("click", e => {
  if (e.target.id === "risk-modal-overlay") {
    e.target.classList.add("is-hidden");
  }
});
document.getElementById("risk-modal-refresh")?.addEventListener("click", async () => {
  document.getElementById("risk-modal-list").innerHTML = `<div style="text-align:center;padding:40px;color:#9CA3AF">重新扫描全市场风险池…（约 30 秒）</div>`;
  await loadMyRisks(true);
  renderRiskModalList(_riskCache);
});

// 进入「我的」页时自动扫一次
const _origSwitchMyTab = typeof switchMyTab === "function" ? switchMyTab : null;
if (_origSwitchMyTab) {
  // 已存在的 switchMyTab 不打断，扫描跟 loadMyList 并行触发
  // 通过 view 切换钩子注入：每次进入 my 视图时 loadMyRisks 一次（后端有缓存，多次无害）
}


// ═══════════════════════════════════════════════════════════
// 价值观筛选器
// ═══════════════════════════════════════════════════════════
let _screenerStrategies = [];

async function loadScreenerStrategies() {
  const grid = document.getElementById("screener-grid");
  if (!grid) return;
  // 已加载 → 不重拉
  if (_screenerStrategies.length) return;

  try {
    const res = await fetch("/api/screener/strategies");
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    _screenerStrategies = data.strategies || [];
    renderScreenerGrid();
  } catch (e) {
    grid.innerHTML = `<div class="screener-error">${fvBadge(e.message, "error", "策略加载失败")} <span>${escapeHtml(e.message)}</span></div>`;
  }
}

function renderScreenerGrid() {
  const grid = document.getElementById("screener-grid");
  const kindLabel = { discovery: "发现型", risk: "避险" };
  grid.innerHTML = _screenerStrategies.map(s => `
    <div class="screener-card" data-id="${s.id}">
      <span class="screener-card-kind ${s.kind}">${kindLabel[s.kind] || s.kind}</span>
      <h3 class="screener-card-name">${escapeHtml(s.name)}</h3>
      <p class="screener-card-tagline">${escapeHtml(s.tagline)}</p>
      <p class="screener-card-rationale">${escapeHtml(s.rationale)}</p>
    </div>
  `).join("");
}

async function applyScreenerStrategy(strategyId) {
  const section = document.getElementById("screener-results-section");
  const grid    = document.getElementById("screener-grid");
  const titleEl    = document.getElementById("screener-results-title");
  const rationaleEl= document.getElementById("screener-results-rationale");
  const listEl     = document.getElementById("screener-results-list");

  const meta = _screenerStrategies.find(s => s.id === strategyId);
  if (meta) {
    titleEl.textContent = meta.name;
    rationaleEl.textContent = meta.rationale;
  }
  grid.style.display = "none";
  section.style.display = "block";
  listEl.innerHTML = `<div style="text-align:center;padding:40px;color:#9CA3AF">扫描中…（首次可能需要拉数据，~5 秒）</div>`;

  try {
    const res = await fetch("/api/screener/apply", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ strategy_id: strategyId }),
    });
    if (!res.ok) {
      let detail = `HTTP ${res.status}`;
      try { const j = await res.json(); if (j.detail) detail = j.detail; } catch (_) {}
      throw new Error(detail);
    }
    const data = await res.json();
    renderScreenerResults(data.items || [], data);
  } catch (e) {
    listEl.innerHTML = `<div class="screener-error">${fvBadge(e.message, "error", "策略扫描失败")} <span>该策略依赖的数据源可能暂时不可用，稍后重试（错误：${escapeHtml(e.message)}）</span></div>`;
  }
}

function renderScreenerResults(items, fullData = null) {
  const listEl = document.getElementById("screener-results-list");
  if (!items.length) {
    // 后端没明确说失败，但 0 条结果可能是「真没人符合」或「数据源静默失败」
    // 给中性 info 徽章 + 后端 hint（若有）
    const hint = (fullData && fullData.error)
      ? fvBadge(fullData.error, "error", "数据源失败")
      : fvBadge("该策略今日无符合条件的标的；若疑数据源失败可稍后重试", "info", "今日无命中");
    listEl.innerHTML = `<div class="screener-empty">${hint}</div>`;
    return;
  }
  listEl.innerHTML = `<div style="margin-bottom:10px;color:#6B7280;font-size:13px">共 <strong style="color:#1F2937">${items.length}</strong> 只</div>` +
    items.map(it => `
      <div class="screener-row" data-code="${it.code}">
        <div class="screener-row-code">
          ${it.code}
          <span class="name">${escapeHtml(it.name || "")}</span>
          ${marketBadgeHtml(it.code)}
        </div>
        <div class="screener-row-meta">
          <div class="metric">${escapeHtml(it.metric || "")}</div>
          ${it.extra ? `<div class="extra">${escapeHtml(it.extra)}</div>` : ""}
        </div>
        <div style="display:flex;gap:6px">
          <button class="my-icon-btn" data-screener-action="diag" data-code="${it.code}">诊股</button>
          <button class="my-icon-btn primary" data-screener-action="watch" data-code="${it.code}">加自选</button>
        </div>
      </div>
    `).join("");
}

// 事件委托
document.getElementById("view-screener").addEventListener("click", e => {
  const card = e.target.closest(".screener-card");
  if (card) {
    e.preventDefault();
    applyScreenerStrategy(card.dataset.id);
    return;
  }
  if (e.target.closest("#screener-back-btn")) {
    e.preventDefault();
    document.getElementById("screener-results-section").style.display = "none";
    document.getElementById("screener-grid").style.display = "";
    return;
  }
  const actionBtn = e.target.closest("[data-screener-action]");
  if (actionBtn) {
    e.preventDefault();
    const code = actionBtn.dataset.code;
    const action = actionBtn.dataset.screenerAction;
    if (action === "diag") {
      diagnoseMyOne(code);
    } else if (action === "watch") {
      addToWatchlistQuick(code);
    }
  }
});

async function addToWatchlistQuick(code) {
  try {
    const res = await fetch("/api/my/add", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ code, type: "watchlist" }),
    });
    if (!res.ok) {
      const d = await res.json().catch(() => ({}));
      throw new Error(d.detail || `HTTP ${res.status}`);
    }
    showToast(`${code} 已加入自选`, "gain");
  } catch (e) {
    showToast(`加自选失败：${e.message}`, "loss");
  }
}


// 业绩预告：进我的页时拉一次，每张卡显示徽章
async function loadMyForecasts() {
  try {
    const res = await fetch("/api/my/forecasts");
    if (!res.ok) return;
    const data = await res.json();
    _myForecasts = data.items || {};
    // 刷新当前列表（让徽章渲染出来）
    if (_myLastItems.length && document.getElementById("my-list")) {
      renderMyList(_myLastItems, _myCurrentTab, _myLastSpot);
    }
  } catch (_) { /* silent */ }
}


// 股东户数变化：异步拉、有显著变化才显示徽章
async function loadMyHolders() {
  try {
    const res = await fetch("/api/my/holders");
    if (!res.ok) return;
    const data = await res.json();
    _myHolders = data.items || {};
    if (_myLastItems.length && document.getElementById("my-list")) {
      renderMyList(_myLastItems, _myCurrentTab, _myLastSpot);
    }
  } catch (_) { /* silent */ }
}


// K 线 sparkline：进我的页时批量拉，每张卡片底部画微型曲线
async function loadMyKlines(items, type) {
  // 找出还没缓存的 code，避免每次都拉
  const need = items.map(it => it.code).filter(c => !_myKlines[c]);
  if (need.length) {
    try {
      const url = `/api/my/kline?codes=${encodeURIComponent(need.join(","))}&days=${_MY_KLINE_DAYS}`;
      const res = await fetch(url);
      if (res.ok) {
        const data = await res.json();
        Object.assign(_myKlines, data.items || {});
        _setMyDataStatus("kline", "success");
      } else {
        _setMyDataStatus("kline", "error", `HTTP ${res.status}：K 线接口失败`);
      }
    } catch (e) {
      _setMyDataStatus("kline", "error", `K 线加载失败：${e.message}`);
    }
  }
  if (_myCurrentTab !== type) return;
  // 渲染图表到每个 my-item-chart 容器
  items.forEach(it => renderItemChart(it.code));
}

// 纯 Canvas 2D 手画：固定高度 92px chart + 22px header，绝对不会溢出
const _CHART_H = 92;     // canvas pixel height
const _CHART_PAD = 6;    // 上下留白

function renderItemChartSkeleton(code) {
  const el = document.querySelector(`.my-item[data-id] .my-item-chart[data-code="${code}"]`);
  if (!el) return;
  el.innerHTML = `
    <div class="chart-header">
      <span class="chart-period skel skel-w-8">30 日走势</span>
      <span class="skel skel-w-6">+0.00%</span>
      <span class="chart-range skel skel-w-16">区间 ¥0 ~ ¥0</span>
    </div>
    <div class="chart-skel"></div>
  `;
}

function renderItemChart(code) {
  const el = document.querySelector(`.my-item[data-id] .my-item-chart[data-code="${code}"]`);
  if (!el) return;
  const series = _myKlines[code];
  if (!series || !series.length) {
    el.style.display = "none";
    el.innerHTML = "";
    return;
  }
  el.style.display = "block";

  // 统计
  const first = series[0], last = series[series.length - 1];
  const values = series.map(p => p.value);
  const lo = Math.min(...values), hi = Math.max(...values);
  const change = last.value - first.value;
  const changePct = first.value > 0 ? (change / first.value * 100) : 0;
  const isUp = change >= 0;
  const lineColor = isUp ? "#DC2626" : "#2563EB";
  const fillColor = isUp ? "rgba(220, 38, 38, 0.10)" : "rgba(37, 99, 235, 0.10)";
  const cls = isUp ? "gain" : "loss";
  const sign = isUp ? "+" : "−";

  el.innerHTML = `
    <div class="chart-header">
      <span class="chart-period">${series.length} 日走势</span>
      <span class="${cls}">${sign}${Math.abs(changePct).toFixed(2)}%</span>
      <span class="chart-range">区间 ¥${lo.toFixed(2)} ~ ¥${hi.toFixed(2)}</span>
      <span class="chart-hover" data-code="${code}"></span>
    </div>
    <canvas class="chart-canvas" data-code="${code}"></canvas>
  `;

  const canvas = el.querySelector("canvas.chart-canvas");
  const hoverEl = el.querySelector(".chart-hover");

  // Hi-DPI 处理：内部分辨率 = CSS 尺寸 × devicePixelRatio
  function drawChart(crossX) {
    const cssW = canvas.clientWidth || 200;
    const cssH = _CHART_H;
    const dpr = window.devicePixelRatio || 1;
    canvas.width = cssW * dpr;
    canvas.height = cssH * dpr;
    canvas.style.width = cssW + "px";
    canvas.style.height = cssH + "px";
    const ctx = canvas.getContext("2d");
    ctx.scale(dpr, dpr);
    ctx.clearRect(0, 0, cssW, cssH);

    const yRange = (hi - lo) || 1;
    const xStep = series.length > 1 ? (cssW - 2 * _CHART_PAD) / (series.length - 1) : 0;
    const pts = series.map((p, i) => {
      const x = _CHART_PAD + i * xStep;
      const y = _CHART_PAD + (1 - (p.value - lo) / yRange) * (cssH - 2 * _CHART_PAD);
      return [x, y];
    });

    // 填充区域
    ctx.beginPath();
    ctx.moveTo(pts[0][0], pts[0][1]);
    pts.forEach(p => ctx.lineTo(p[0], p[1]));
    ctx.lineTo(pts[pts.length - 1][0], cssH - _CHART_PAD);
    ctx.lineTo(pts[0][0], cssH - _CHART_PAD);
    ctx.closePath();
    ctx.fillStyle = fillColor;
    ctx.fill();

    // 主曲线
    ctx.beginPath();
    ctx.moveTo(pts[0][0], pts[0][1]);
    pts.forEach((p, i) => { if (i > 0) ctx.lineTo(p[0], p[1]); });
    ctx.strokeStyle = lineColor;
    ctx.lineWidth = 1.5;
    ctx.lineJoin = "round";
    ctx.lineCap = "round";
    ctx.stroke();

    // hover 十字光标 + 圆点
    if (crossX != null && crossX >= 0 && crossX <= cssW) {
      const ratio = Math.max(0, Math.min(1, (crossX - _CHART_PAD) / (cssW - 2 * _CHART_PAD)));
      const idx = Math.round(ratio * (series.length - 1));
      const pt = pts[idx];
      if (pt) {
        ctx.setLineDash([2, 2]);
        ctx.strokeStyle = "#9CA3AF";
        ctx.lineWidth = 0.6;
        ctx.beginPath();
        ctx.moveTo(pt[0], 0);
        ctx.lineTo(pt[0], cssH);
        ctx.stroke();
        ctx.setLineDash([]);
        ctx.fillStyle = lineColor;
        ctx.beginPath();
        ctx.arc(pt[0], pt[1], 2.5, 0, Math.PI * 2);
        ctx.fill();
        hoverEl.innerHTML = `<strong>${series[idx].time}</strong> ¥${series[idx].value.toFixed(2)}`;
      }
    } else {
      hoverEl.textContent = "";
    }
  }

  drawChart(null);

  // hover 重绘
  canvas.addEventListener("mousemove", e => {
    const rect = canvas.getBoundingClientRect();
    drawChart(e.clientX - rect.left);
  });
  canvas.addEventListener("mouseleave", () => drawChart(null));

  // 容器宽变化时重绘
  if (typeof ResizeObserver !== "undefined") {
    const ro = new ResizeObserver(() => drawChart(null));
    ro.observe(canvas);
  }
}
