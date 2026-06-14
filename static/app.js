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
};

function getCurrentView() {
  const h = location.hash || "#/allocation";
  return h.includes("diagnose") ? "diagnose" : "allocation";
}

function switchView(view, opts = {}) {
  const all = ["allocation", "diagnose"];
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

  // 动画
  if (!opts.silent) {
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
  // 诊股页
  const diag = loadDiagInput();
  if (diag && diag.code) {
    const el = document.getElementById("single-stock-input");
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

async function runDiagnoseOnly() {
  const code = document.getElementById("single-stock-input").value.trim();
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

  // 数字：直接渲染终值，不再做 1.2s 的 onUpdate 重写（每帧 reflow 是结果页大头）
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
    const err = rating.error || "暂无机构研报";
    researchStr = `&ensp;<span style="font-size:12px;color:var(--text-5)" title="${escHtml(err)}">研报数据 —</span>`;
  }

  left.innerHTML = `
    <div class="card-title-row">
      <span class="stock-name">${nameDisplay}</span>
      <span class="stock-code">${s.code}</span>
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

  // Veto info
  if (s.vetoed && s.veto_reason) {
    const vp = document.createElement("p");
    vp.style.cssText = "color:var(--down);font-size:13px;margin-bottom:14px;padding:8px 12px;background:var(--fail-bg);border-radius:6px;";
    vp.textContent = "否决原因：" + s.veto_reason;
    card.appendChild(vp);
  }

  // Fetch error
  if (s.fetch_error) {
    const ep = document.createElement("p");
    ep.style.cssText = "color:var(--down);font-size:13px;margin-bottom:14px;";
    ep.textContent = "数据获取失败：" + s.fetch_error;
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
    const reason = s.catalysts.error || "近 30 天内未检索到公告";
    empty.innerHTML = `
      <div class="catalysts-h">
        <span class="catalysts-label">近 30 天催化剂</span>
        <span class="catalysts-count" style="color:var(--text-5)">${escHtml(reason)}</span>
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

  const wrapper = document.createElement("div");

  const row = document.createElement("div");
  row.className = "dim-row";
  row.innerHTML = `
    <span class="dim-name-cell">${label}</span>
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
      // 关键：清掉上一次收起留下的 inline opacity/height（否则 gsap.from 会从 0 to 0 变空白）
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

  // 证据等级徽章（学自 Serenity 方法论）：strong=硬数据，medium=统计/技术，weak=软信号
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
    `<tr><td colspan="6" class="err-row">数据错误：${escHtml(e)}</td></tr>`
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
        <span class="export-label">报告含诊断 + 三套方案 + 清单 + 免责声明</span>
      </div>
    </div>
  `;
  return bar;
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
    if (view === "diagnose" && active.id === "single-stock-input") {
      runDiagnoseOnly();
    } else if (view === "allocation" &&
               (active.classList.contains("stock-input") || active.id === "capital-input")) {
      runDiagnosis();
    }
  });
});
