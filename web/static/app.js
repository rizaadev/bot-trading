/* Octaviq v7.1 — Swiss Precision Quant Terminal Controller
   Conforms strictly to docs/UI_DESIGN_SYSTEM.md */

const ICON = {
  play: `<svg width="12" height="12" viewBox="0 0 24 24" fill="currentColor"><polygon points="6 4 20 12 6 20 6 4"/></svg>`,
  pause: `<svg width="12" height="12" viewBox="0 0 24 24" fill="currentColor"><rect x="6" y="4" width="4" height="16"/><rect x="14" y="4" width="4" height="16"/></svg>`,
  refresh: `<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="square"><polyline points="23 4 23 10 17 10"/><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"/></svg>`,
  shield: `<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="square"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/><line x1="12" y1="8" x2="12" y2="12"/><line x1="12" y1="16" x2="12.01" y2="16"/></svg>`,
  crosshair: `<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="square"><circle cx="12" cy="12" r="8"/><line x1="12" y1="2" x2="12" y2="6"/><line x1="12" y1="18" x2="12" y2="22"/><line x1="2" y1="12" x2="6" y2="12"/><line x1="18" y1="12" x2="22" y2="12"/></svg>`,
  compass: `<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="square"><circle cx="12" cy="12" r="9"/><polygon points="16.24 7.76 14.12 14.12 7.76 16.24 9.88 9.88 16.24 7.76"/></svg>`,
  bolt: `<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="square"><polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/></svg>`,
  info: `<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="square"><circle cx="12" cy="12" r="9"/><line x1="12" y1="16" x2="12" y2="12"/><line x1="12" y1="8" x2="12.01" y2="8"/></svg>`,
  check: `<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="square"><polyline points="20 6 9 17 4 12"/></svg>`,
  alert: `<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="square"><polygon points="12 3 22 20 2 20 12 3"/><line x1="12" y1="10" x2="12" y2="14"/><line x1="12" y1="17" x2="12.01" y2="17"/></svg>`,
};

const THEME_PALETTES = {
  dark: {
    pane: "#121723",
    grid: "#1A2234",
    hairline: "#253047",
    inkMuted: "#7C8BA1",
    crossLine: "#364563",
    crossBg: "#20293D",
    accent: "#E5A93C",
    pos: "#16C784",
    neg: "#EA4359",
    tech: "#5B9BF8",
  },
  light: {
    pane: "#FFFFFF",
    grid: "#EEF2F7",
    hairline: "#CBD5E1",
    inkMuted: "#64748B",
    crossLine: "#94A3B8",
    crossBg: "#334155",
    accent: "#B45309",
    pos: "#059669",
    neg: "#DC2626",
    tech: "#2563EB",
  },
};

const PALETTE = { ...THEME_PALETTES.dark };

const TIMEFRAME_SEC = {
  "1s": 1,
  "1m": 60,
  "3m": 180,
  "5m": 300,
  "15m": 900,
  "30m": 1800,
  "1h": 3600,
  "2h": 7200,
  "4h": 14400,
  "6h": 21600,
  "12h": 43200,
  "1d": 86400,
  "3d": 259200,
  "1w": 604800,
  "1M": 2592000,
};

const state = {
  summary: null,
  settings: null,
  activeTab: "live",
  selectedSymbol: "BTC/USDT",
  selectedTimeframe: "1h",
  quoteMeta: {},
  lastTickPrices: {},
  lastTapeAt: {},
  sentinelTape: [],
  sentinel: null,
  sentinelTimer: null,
  isScanningCycle: false,
  lastOptimizerBest: null,
  aiProvidersSnap: null,
  aiProvidersFetchedAt: 0,
  ws: null,
  wsReconnectTimer: null,
  wsPingTimer: null,
  wsReconnectAttempts: 0,
  chartReqId: 0,
  newsReqId: 0,
  liveRefreshPromise: null,
  latestOrderbook: null,
  prevObBids: new Map(),
  prevObAsks: new Map(),
  obTickGroup: 0,
  recentTrades: [],
  lastCandle: null,
  candleByTime: new Map(),
  lastChartData: null,
  posPriceLines: [],
  charts: {
    main: null,
    candleSeries: null,
    volumeSeries: null,
    ema21Series: null,
    ema50Series: null,
    bbUpperSeries: null,
    bbLowerSeries: null,
    vwapSeries: null,
    rsiChart: null,
    rsiSeries: null,
    paperEq: null,
    paperEqSeries: null,
    backtest: null,
    btEqSeries: null,
    btBenchSeries: null,
    portfolio: null,
    pfEqSeries: null,
    pfBenchSeries: null,
  },
  syncingRsiScale: false,
};

const $ = (id) => document.getElementById(id);

function fmtUsd(v) {
  const num = Number(v || 0);
  const sign = num < 0 ? "-" : "";
  return `${sign}$${Math.abs(num).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

function fmtCompactUsd(v) {
  const num = Number(v || 0);
  if (num >= 1e9) return `$${(num / 1e9).toFixed(2)}B`;
  if (num >= 1e6) return `$${(num / 1e6).toFixed(1)}M`;
  if (num >= 1e3) return `$${(num / 1e3).toFixed(1)}K`;
  return fmtUsd(num);
}

function fmtPrice(v, quoteCurrency = "USD") {
  const num = Number(v || 0);
  const cur = String(quoteCurrency || "USD").toUpperCase();
  if (cur === "IDR") return `Rp ${Math.round(num).toLocaleString("id-ID")}`;
  if (cur === "JPY") return `¥${num.toFixed(3)}`;
  if (num >= 1000) return `$${num.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
  if (num >= 1) return `$${num.toFixed(4)}`;
  return `$${num.toFixed(6)}`;
}

function inferInstrumentBadge(sym, scan = null) {
  if (scan?.badge) return scan.badge;
  const s = String(sym || "").toUpperCase();
  if (s.startsWith("PAXG") || s.startsWith("XAUT") || s.startsWith("XAU") || s.startsWith("XAG") || s.startsWith("WTI") || s.endsWith("=F")) return "CMDTY";
  if (s.includes("/")) {
    const base = s.split("/")[0];
    const quote = s.split("/")[1];
    if (["EUR", "GBP", "USD", "JPY", "AUD", "NZD", "CAD", "CHF", "IDR"].includes(base) && ["USD", "JPY", "IDR", "EUR", "GBP"].includes(quote)) return "FX";
    return "CRYPTO";
  }
  if (["SPY", "QQQ", "DIA", "IWM", "GLD", "SLV", "TLT", "VOO", "VTI"].includes(s)) return "ETF";
  return "STOCK";
}

function inferQuoteCurrency(sym, scan = null) {
  if (scan?.quote_currency) return scan.quote_currency;
  const s = String(sym || "").toUpperCase();
  if (s.endsWith(".JK") || s.endsWith("/IDR")) return "IDR";
  if (s.endsWith("/JPY") || s.endsWith(".T")) return "JPY";
  return "USD";
}

function fmtPct(v) {
  const num = Number(v || 0);
  return `${num >= 0 ? "+" : ""}${num.toFixed(2)}%`;
}

function fmtShortTime(iso) {
  if (!iso) return "--";
  try {
    const d = new Date(iso);
    return d.toLocaleString("id-ID", { month: "short", day: "2-digit", hour: "2-digit", minute: "2-digit" });
  } catch {
    return iso;
  }
}

function escapeHtml(str) {
  return String(str ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function safeHref(url) {
  try {
    const u = new URL(String(url || ""), location.origin);
    if (u.protocol === "https:" || u.protocol === "http:") {
      return u.href;
    }
  } catch {
    // ignore malformed URL
  }
  return "#";
}

async function withButtonLoading(btn, busyHtml, fn) {
  if (!btn) return fn();
  const prevHtml = btn.innerHTML;
  const prevDisabled = btn.disabled;
  btn.disabled = true;
  btn.classList.add("is-loading");
  if (busyHtml) btn.innerHTML = busyHtml;
  try {
    return await fn();
  } finally {
    btn.classList.remove("is-loading");
    btn.innerHTML = prevHtml;
    btn.disabled = prevDisabled;
  }
}

function toast(msg, kind = "info") {
  const box = $("toastContainer");
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  const ic = kind === "ok" ? ICON.check : kind === "err" ? ICON.alert : ICON.info;
  el.innerHTML = `<span style="display:flex;flex-shrink:0;">${ic}</span><span>${escapeHtml(msg)}</span>`;
  box.appendChild(el);
  setTimeout(() => el.remove(), 4500);
}

async function apiFetch(url, options = {}) {
  const res = await fetch(url, {
    credentials: "same-origin",
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const data = await res.json().catch(() => ({}));
  if (res.status === 401 && !url.startsWith("/api/auth/")) {
    showAuthGate("Sesi operator berakhir. Silakan login kembali.");
    throw new Error(data.detail || "Autentikasi diperlukan.");
  }
  if (!res.ok) {
    let errMsg = `HTTP ${res.status}`;
    if (typeof data.detail === "string" && data.detail.trim()) {
      errMsg = data.detail;
    } else if (Array.isArray(data.detail) && data.detail.length) {
      errMsg = data.detail
        .map((it) => {
          const fld = Array.isArray(it?.loc) ? it.loc.slice(1).join(".") : "field";
          return `${fld}: ${it?.msg || "nilai tidak valid"}`;
        })
        .join("; ");
    }
    throw new Error(errMsg);
  }
  return data;
}

function showAuthGate(errorMsg = "") {
  if (state.wsReconnectTimer) {
    clearTimeout(state.wsReconnectTimer);
    state.wsReconnectTimer = null;
  }
  if (state.wsPingTimer) {
    clearInterval(state.wsPingTimer);
    state.wsPingTimer = null;
  }
  if (state.ws) {
    try {
      state.ws.onclose = null;
      state.ws.close();
    } catch {
      // ignore
    }
    state.ws = null;
  }
  const gate = $("authGate");
  const alreadyOpen = gate && !gate.classList.contains("hidden");
  const shell = $("terminalShell");
  if (gate) gate.classList.remove("hidden");
  if (shell) shell.classList.add("hidden");
  if (state.sentinel) state.sentinel.stop();
  $("sentinelRoamCanvas")?.classList.add("hidden");
  const errEl = $("loginError");
  if (errEl) {
    if (errorMsg) {
      errEl.textContent = errorMsg;
      errEl.classList.remove("hidden");
    } else {
      errEl.classList.add("hidden");
    }
  }
  if (!alreadyOpen) {
    setTimeout(() => $("loginUsername")?.focus(), 40);
  }
}

function hideAuthGate(username = "", authEnabled = false) {
  $("authGate")?.classList.add("hidden");
  $("terminalShell")?.classList.remove("hidden");
  const opRow = $("operatorRow");
  if (opRow) {
    if (authEnabled) {
      opRow.classList.remove("hidden");
      $("operatorNameBadge").textContent = `OP: ${username || "operator"}`;
    } else {
      opRow.classList.add("hidden");
    }
  }
  const authBadge = $("authStateBadge");
  if (authBadge) {
    authBadge.className = authEnabled ? "stamp stamp-pos" : "stamp stamp-muted";
    authBadge.textContent = authEnabled ? `AUTH: ${username}` : "AUTH OFF";
  }
}

function dedupeTimeSeries(points) {
  const map = new Map();
  for (const pt of points) {
    if (pt && Number.isFinite(pt.time) && Number.isFinite(pt.value)) {
      map.set(pt.time, pt.value);
    }
  }
  return Array.from(map.entries())
    .sort((a, b) => a[0] - b[0])
    .map(([time, value]) => ({ time, value }));
}

function computeCandleDeltaPct(candles) {
  if (!candles || candles.length < 2) return null;
  const last = Number(candles[candles.length - 1].close);
  const lookbackIdx = Math.max(0, candles.length - 25);
  const ref = Number(candles[lookbackIdx].close);
  if (!Number.isFinite(last) || !Number.isFinite(ref) || ref <= 0) return null;
  return ((last - ref) / ref) * 100;
}

function openConfirmModal(title, message) {
  return new Promise((resolve) => {
    const modal = $("confirmModal");
    $("confirmTitle").textContent = title;
    $("confirmMessage").textContent = message;
    modal.classList.remove("hidden");

    const cleanup = (result) => {
      modal.classList.add("hidden");
      $("confirmOk").removeEventListener("click", onOk);
      $("confirmCancel").removeEventListener("click", onCancel);
      modal.removeEventListener("click", onBackdrop);
      document.removeEventListener("keydown", onEsc);
      resolve(result);
    };

    const onOk = () => cleanup(true);
    const onCancel = () => cleanup(false);
    const onBackdrop = (e) => {
      if (e.target === modal) cleanup(false);
    };
    const onEsc = (e) => {
      if (e.key === "Escape") cleanup(false);
    };

    $("confirmOk").addEventListener("click", onOk);
    $("confirmCancel").addEventListener("click", onCancel);
    modal.addEventListener("click", onBackdrop);
    document.addEventListener("keydown", onEsc);
  });
}

/* ==================== Charts Setup (Aligned to UI_DESIGN_SYSTEM.md) ==================== */

function chartBaseOptions(height) {
  return {
    height,
    layout: {
      background: { color: PALETTE.pane },
      textColor: PALETTE.inkMuted,
      fontFamily: "IBM Plex Mono, Cascadia Code, Consolas, monospace",
      fontSize: 10.5,
    },
    grid: {
      vertLines: { color: PALETTE.grid },
      horzLines: { color: PALETTE.grid },
    },
    rightPriceScale: { borderColor: PALETTE.hairline },
    timeScale: { borderColor: PALETTE.hairline, timeVisible: true, secondsVisible: false },
    crosshair: {
      mode: LightweightCharts.CrosshairMode.Normal,
      vertLine: { color: PALETTE.crossLine, labelBackgroundColor: PALETTE.crossBg },
      horzLine: { color: PALETTE.crossLine, labelBackgroundColor: PALETTE.crossBg },
    },
  };
}

function applyThemeToCharts() {
  const shared = {
    layout: {
      background: { color: PALETTE.pane },
      textColor: PALETTE.inkMuted,
    },
    grid: {
      vertLines: { color: PALETTE.grid },
      horzLines: { color: PALETTE.grid },
    },
    rightPriceScale: { borderColor: PALETTE.hairline },
    timeScale: { borderColor: PALETTE.hairline },
    crosshair: {
      vertLine: { color: PALETTE.crossLine, labelBackgroundColor: PALETTE.crossBg },
      horzLine: { color: PALETTE.crossLine, labelBackgroundColor: PALETTE.crossBg },
    },
  };
  for (const ch of [state.charts.main, state.charts.rsiChart, state.charts.paperEq, state.charts.backtest, state.charts.portfolio]) {
    if (ch) ch.applyOptions(shared);
  }
  if (state.charts.candleSeries) {
    state.charts.candleSeries.applyOptions({
      upColor: PALETTE.pos,
      downColor: PALETTE.neg,
      wickUpColor: PALETTE.pos,
      wickDownColor: PALETTE.neg,
    });
  }
  if (state.charts.ema21Series) state.charts.ema21Series.applyOptions({ color: PALETTE.tech });
  if (state.charts.ema50Series) state.charts.ema50Series.applyOptions({ color: PALETTE.accent });
  if (state.charts.bbUpperSeries) state.charts.bbUpperSeries.applyOptions({ color: PALETTE.inkMuted });
  if (state.charts.bbLowerSeries) state.charts.bbLowerSeries.applyOptions({ color: PALETTE.inkMuted });
  if (state.charts.vwapSeries) state.charts.vwapSeries.applyOptions({ color: PALETTE.accent });
  if (state.charts.rsiSeries) state.charts.rsiSeries.applyOptions({ color: PALETTE.tech });
  if (state.charts.paperEqSeries) {
    const isLight = document.documentElement.getAttribute("data-theme") === "light";
    state.charts.paperEqSeries.applyOptions({
      lineColor: PALETTE.pos,
      topColor: isLight ? "rgba(5, 150, 105, 0.18)" : "rgba(22, 199, 132, 0.18)",
      bottomColor: "rgba(5, 150, 105, 0.00)",
    });
  }
  if (state.charts.btEqSeries) state.charts.btEqSeries.applyOptions({ color: PALETTE.pos });
  if (state.charts.btBenchSeries) state.charts.btBenchSeries.applyOptions({ color: PALETTE.inkMuted });
  if (state.charts.pfEqSeries) state.charts.pfEqSeries.applyOptions({ color: PALETTE.pos });
  if (state.charts.pfBenchSeries) state.charts.pfBenchSeries.applyOptions({ color: PALETTE.inkMuted });
}

function applyTheme(theme, persist = true) {
  const next = theme === "light" ? "light" : "dark";
  document.documentElement.setAttribute("data-theme", next);
  Object.assign(PALETTE, THEME_PALETTES[next]);
  if (persist) {
    try {
      localStorage.setItem("octaviq_theme", next);
    } catch {
      // ignore storage errors
    }
  }
  if ($("themeToggleIcon")) $("themeToggleIcon").textContent = next === "light" ? "☾" : "☀";
  if ($("themeToggleLabel")) $("themeToggleLabel").textContent = next === "light" ? "Mode Gelap" : "Mode Terang";
  applyThemeToCharts();
}

function initCharts() {
  if (typeof LightweightCharts === "undefined") {
    toast("Library chart gagal dimuat.", "err");
    return;
  }

  const mainEl = $("mainChart");
  const mainChart = LightweightCharts.createChart(mainEl, chartBaseOptions(450));
  state.charts.main = mainChart;
  state.charts.candleSeries = mainChart.addCandlestickSeries({
    upColor: PALETTE.pos,
    downColor: PALETTE.neg,
    borderVisible: false,
    wickUpColor: PALETTE.pos,
    wickDownColor: PALETTE.neg,
  });
  state.charts.volumeSeries = mainChart.addHistogramSeries({
    priceFormat: { type: "volume" },
    priceScaleId: "",
    lastValueVisible: false,
    priceLineVisible: false,
  });
  state.charts.volumeSeries.priceScale().applyOptions({
    scaleMargins: { top: 0.82, bottom: 0.0 },
  });
  state.charts.ema21Series = mainChart.addLineSeries({
    color: PALETTE.tech,
    lineWidth: 1.5,
    priceLineVisible: false,
    lastValueVisible: false,
  });
  state.charts.ema50Series = mainChart.addLineSeries({
    color: PALETTE.accent,
    lineWidth: 1.5,
    priceLineVisible: false,
    lastValueVisible: false,
  });
  state.charts.bbUpperSeries = mainChart.addLineSeries({
    color: PALETTE.inkMuted,
    lineWidth: 1,
    lineStyle: LightweightCharts.LineStyle.Dotted,
    priceLineVisible: false,
    lastValueVisible: false,
    visible: false,
  });
  state.charts.bbLowerSeries = mainChart.addLineSeries({
    color: PALETTE.inkMuted,
    lineWidth: 1,
    lineStyle: LightweightCharts.LineStyle.Dotted,
    priceLineVisible: false,
    lastValueVisible: false,
    visible: false,
  });
  state.charts.vwapSeries = mainChart.addLineSeries({
    color: PALETTE.accent,
    lineWidth: 1.5,
    lineStyle: LightweightCharts.LineStyle.Dashed,
    priceLineVisible: false,
    lastValueVisible: false,
    visible: false,
  });

  const rsiEl = $("rsiChart");
  if (rsiEl) {
    const rsiChart = LightweightCharts.createChart(rsiEl, {
      ...chartBaseOptions(116),
      rightPriceScale: { borderColor: PALETTE.hairline, autoScale: true },
    });
    const rsiSeries = rsiChart.addLineSeries({
      color: PALETTE.tech,
      lineWidth: 1.5,
      priceLineVisible: false,
      lastValueVisible: true,
    });
    rsiSeries.createPriceLine({ price: 70, color: PALETTE.neg, lineWidth: 1, lineStyle: LightweightCharts.LineStyle.Dotted, axisLabelVisible: false });
    rsiSeries.createPriceLine({ price: 30, color: PALETTE.pos, lineWidth: 1, lineStyle: LightweightCharts.LineStyle.Dotted, axisLabelVisible: false });
    state.charts.rsiChart = rsiChart;
    state.charts.rsiSeries = rsiSeries;
    mainChart.timeScale().subscribeVisibleLogicalRangeChange((range) => {
      if (!range || state.syncingRsiScale || !state.charts.rsiChart) return;
      state.syncingRsiScale = true;
      try {
        state.charts.rsiChart.timeScale().setVisibleLogicalRange(range);
      } finally {
        state.syncingRsiScale = false;
      }
    });
    rsiChart.timeScale().subscribeVisibleLogicalRangeChange((range) => {
      if (!range || state.syncingRsiScale || !state.charts.main) return;
      state.syncingRsiScale = true;
      try {
        state.charts.main.timeScale().setVisibleLogicalRange(range);
      } finally {
        state.syncingRsiScale = false;
      }
    });
  }

  mainChart.subscribeCrosshairMove((param) => {
    const hud = $("chartCrosshairHud");
    if (!hud) return;
    let bar = null;
    if (param && param.time && param.seriesData && state.charts.candleSeries) {
      const pt = param.seriesData.get(state.charts.candleSeries);
      if (pt && Number.isFinite(pt.close)) {
        bar = { ...pt, volume: state.candleByTime.get(pt.time)?.volume ?? 0 };
      }
    }
    if (!bar) bar = state.lastCandle;
    renderChartCrosshairHud(bar);
  });

  const eqEl = $("paperEquityChart");
  const paperEq = LightweightCharts.createChart(eqEl, chartBaseOptions(370));
  state.charts.paperEq = paperEq;
  state.charts.paperEqSeries = paperEq.addAreaSeries({
    lineColor: PALETTE.pos,
    topColor: "rgba(22, 199, 132, 0.16)",
    bottomColor: "rgba(22, 199, 132, 0.00)",
    lineWidth: 1.75,
  });

  const btEl = $("backtestChart");
  const btChart = LightweightCharts.createChart(btEl, chartBaseOptions(340));
  state.charts.backtest = btChart;
  state.charts.btEqSeries = btChart.addLineSeries({ color: PALETTE.pos, lineWidth: 2, title: "Strategy" });
  state.charts.btBenchSeries = btChart.addLineSeries({
    color: PALETTE.inkMuted,
    lineWidth: 1.5,
    lineStyle: LightweightCharts.LineStyle.Dashed,
    title: "Buy & Hold",
  });

  const pfEl = $("portfolioChart");
  const pfChart = LightweightCharts.createChart(pfEl, chartBaseOptions(340));
  state.charts.portfolio = pfChart;
  state.charts.pfEqSeries = pfChart.addLineSeries({ color: PALETTE.pos, lineWidth: 2, title: "Portfolio" });
  state.charts.pfBenchSeries = pfChart.addLineSeries({
    color: PALETTE.inkMuted,
    lineWidth: 1.5,
    lineStyle: LightweightCharts.LineStyle.Dashed,
    title: "Equal-Weight B&H",
  });

  const ro = new ResizeObserver(() => resizeCharts());
  ro.observe(mainEl);
  if ($("rsiChart")) ro.observe($("rsiChart"));
  ro.observe(eqEl);
  ro.observe(btEl);
  ro.observe(pfEl);
}

function resizeCharts() {
  if (state.charts.main && $("mainChart").clientWidth > 0) {
    state.charts.main.applyOptions({ width: $("mainChart").clientWidth });
  }
  if (state.charts.rsiChart && $("rsiChart")?.clientWidth > 0) {
    state.charts.rsiChart.applyOptions({ width: $("rsiChart").clientWidth });
  }
  if (state.charts.paperEq && $("paperEquityChart").clientWidth > 0) {
    state.charts.paperEq.applyOptions({ width: $("paperEquityChart").clientWidth });
  }
  if (state.charts.backtest && $("backtestChart").clientWidth > 0) {
    state.charts.backtest.applyOptions({ width: $("backtestChart").clientWidth });
  }
  if (state.charts.portfolio && $("portfolioChart").clientWidth > 0) {
    state.charts.portfolio.applyOptions({ width: $("portfolioChart").clientWidth });
  }
}

/* ==================== Shared Render Helpers ==================== */

function buildMonteCarloFanSvg(mc) {
  const fan = Array.isArray(mc?.percentile_fan) ? mc.percentile_fan : [];
  if (fan.length < 2) return "";
  const samplePaths = Array.isArray(mc?.sample_paths) ? mc.sample_paths : [];
  const w = 680;
  const h = 188;
  const padL = 56;
  const padR = 16;
  const padT = 14;
  const padB = 22;
  const plotW = w - padL - padR;
  const plotH = h - padT - padB;

  const allVals = [
    ...fan.flatMap((pt) => [pt.p05, pt.p25, pt.p50, pt.p75, pt.p95].map(Number)),
    ...samplePaths.flat().map(Number),
  ].filter(Number.isFinite);
  if (!allVals.length) return "";
  const initVal = Number(fan[0]?.p50 || allVals[0] || 10000);
  const minV = Math.min(...allVals, initVal) * 0.992;
  const maxV = Math.max(...allVals, initVal) * 1.008;
  const spanV = Math.max(1e-6, maxV - minV);
  const maxStep = Math.max(1, fan.length - 1);

  const sx = (i) => padL + (i / maxStep) * plotW;
  const sy = (v) => padT + plotH - ((Number(v) - minV) / spanV) * plotH;

  const polyBand = (upperKey, lowerKey) => {
    const top = fan.map((pt, i) => `${sx(i).toFixed(1)},${sy(pt[upperKey]).toFixed(1)}`).join(" ");
    const bot = fan
      .slice()
      .reverse()
      .map((pt, ri) => `${sx(fan.length - 1 - ri).toFixed(1)},${sy(pt[lowerKey]).toFixed(1)}`)
      .join(" ");
    return `${top} ${bot}`;
  };
  const linePts = (key) => fan.map((pt, i) => `${sx(i).toFixed(1)},${sy(pt[key]).toFixed(1)}`).join(" ");

  const trajHtml = samplePaths
    .map((path, pIdx) => {
      if (!Array.isArray(path) || path.length < 2) return "";
      const pts = path
        .map((v, i) => `${sx(Math.min(i, maxStep)).toFixed(1)},${sy(v).toFixed(1)}`)
        .join(" ");
      const endVal = Number(path[path.length - 1] ?? initVal);
      const col = endVal >= initVal ? "var(--pos)" : "var(--neg)";
      const delayMs = Math.min(480, pIdx * 18);
      return `<polyline class="mc-traj-path" points="${pts}" stroke="${col}" opacity="0.22" style="animation-delay:${delayMs}ms;" />`;
    })
    .join("");

  const yInit = sy(initVal).toFixed(1);
  const yTop = sy(maxV).toFixed(1);
  const yMid = sy((maxV + minV) / 2).toFixed(1);
  const yBot = sy(minV).toFixed(1);

  return `
    <div class="mc-cone-wrap">
      <div class="mc-cone-head mono">
        <span>FORWARD MONTE CARLO RUIN CONE (${samplePaths.length ? `${samplePaths.length} REAL PATHS · ` : ""}P05–P95)</span>
        <span class="mc-hover-readout">
          <span class="text-pos">P50 ${fmtUsd(mc.median_final_equity)}</span> ·
          <span class="text-neg">P05 ${fmtUsd(mc.p05_final_equity)}</span> ·
          <span class="text-muted">Hover grafik untuk inspeksi</span>
        </span>
      </div>
      <svg class="mc-cone-svg" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" role="img" aria-label="Monte Carlo Ruin Cone">
        <line x1="${padL}" y1="${yTop}" x2="${w - padR}" y2="${yTop}" stroke="var(--border-hairline)" stroke-width="1" />
        <line x1="${padL}" y1="${yMid}" x2="${w - padR}" y2="${yMid}" stroke="var(--border-hairline)" stroke-width="1" />
        <line x1="${padL}" y1="${yBot}" x2="${w - padR}" y2="${yBot}" stroke="var(--border-hairline)" stroke-width="1" />
        <line x1="${padL}" y1="${yInit}" x2="${w - padR}" y2="${yInit}" stroke="var(--accent)" stroke-dasharray="4 3" stroke-width="1" opacity="0.7" />
        <polygon points="${polyBand("p95", "p05")}" fill="var(--tech)" opacity="0.11" />
        <polygon points="${polyBand("p75", "p25")}" fill="var(--pos)" opacity="0.16" />
        ${trajHtml}
        <polyline points="${linePts("p95")}" fill="none" stroke="var(--pos)" stroke-width="1" opacity="0.6" />
        <polyline points="${linePts("p05")}" fill="none" stroke="var(--neg)" stroke-width="1.25" opacity="0.85" />
        <polyline points="${linePts("p50")}" fill="none" stroke="var(--pos)" stroke-width="2.1" />
        <line class="mc-crosshair-line hidden" x1="${padL}" y1="${padT}" x2="${padL}" y2="${h - padB}" />
        <circle class="mc-hover-dot mc-dot-p95 hidden" cx="0" cy="0" r="3" fill="var(--pos)" />
        <circle class="mc-hover-dot mc-dot-p50 hidden" cx="0" cy="0" r="3.6" fill="var(--accent)" />
        <circle class="mc-hover-dot mc-dot-p05 hidden" cx="0" cy="0" r="3" fill="var(--neg)" />
        <text x="${padL - 5}" y="${Number(yTop) + 4}" text-anchor="end" fill="var(--ink-muted)" font-size="9.5" font-family="var(--font-mono)">${fmtCompactUsd(maxV)}</text>
        <text x="${padL - 5}" y="${Number(yMid) + 4}" text-anchor="end" fill="var(--ink-muted)" font-size="9.5" font-family="var(--font-mono)">${fmtCompactUsd((maxV + minV) / 2)}</text>
        <text x="${padL - 5}" y="${Number(yBot) + 3}" text-anchor="end" fill="var(--ink-muted)" font-size="9.5" font-family="var(--font-mono)">${fmtCompactUsd(minV)}</text>
        <text x="${padL}" y="${h - 5}" fill="var(--ink-muted)" font-size="9" font-family="var(--font-mono)">T+0</text>
        <text x="${w - padR}" y="${h - 5}" text-anchor="end" fill="var(--ink-muted)" font-size="9" font-family="var(--font-mono)">T+${fan[fan.length - 1].step} TRADES</text>
      </svg>
    </div>
  `;
}

function attachMonteCarloHover(containerEl, mc) {
  const fan = Array.isArray(mc?.percentile_fan) ? mc.percentile_fan : [];
  const svg = containerEl?.querySelector(".mc-cone-svg");
  const readout = containerEl?.querySelector(".mc-hover-readout");
  if (!svg || !readout || fan.length < 2) return;

  const samplePaths = Array.isArray(mc?.sample_paths) ? mc.sample_paths : [];
  const w = 680;
  const h = 188;
  const padL = 56;
  const padR = 16;
  const padT = 14;
  const padB = 22;
  const plotW = w - padL - padR;
  const plotH = h - padT - padB;
  const allVals = [
    ...fan.flatMap((pt) => [pt.p05, pt.p25, pt.p50, pt.p75, pt.p95].map(Number)),
    ...samplePaths.flat().map(Number),
  ].filter(Number.isFinite);
  const initVal = Number(fan[0]?.p50 || allVals[0] || 10000);
  const minV = Math.min(...allVals, initVal) * 0.992;
  const maxV = Math.max(...allVals, initVal) * 1.008;
  const spanV = Math.max(1e-6, maxV - minV);
  const maxStep = Math.max(1, fan.length - 1);
  const sx = (i) => padL + (i / maxStep) * plotW;
  const sy = (v) => padT + plotH - ((Number(v) - minV) / spanV) * plotH;

  const line = svg.querySelector(".mc-crosshair-line");
  const d95 = svg.querySelector(".mc-dot-p95");
  const d50 = svg.querySelector(".mc-dot-p50");
  const d05 = svg.querySelector(".mc-dot-p05");
  const defaultHtml = readout.innerHTML;

  svg.addEventListener("mousemove", (ev) => {
    const rect = svg.getBoundingClientRect();
    if (!rect.width) return;
    const svgX = ((ev.clientX - rect.left) / rect.width) * w;
    const rel = Math.max(0, Math.min(1, (svgX - padL) / plotW));
    const idx = Math.round(rel * maxStep);
    const pt = fan[idx];
    if (!pt) return;
    const xPos = sx(idx).toFixed(1);
    line?.setAttribute("x1", xPos);
    line?.setAttribute("x2", xPos);
    line?.classList.remove("hidden");
    d95?.setAttribute("cx", xPos);
    d95?.setAttribute("cy", sy(pt.p95).toFixed(1));
    d95?.classList.remove("hidden");
    d50?.setAttribute("cx", xPos);
    d50?.setAttribute("cy", sy(pt.p50).toFixed(1));
    d50?.classList.remove("hidden");
    d05?.setAttribute("cx", xPos);
    d05?.setAttribute("cy", sy(pt.p05).toFixed(1));
    d05?.classList.remove("hidden");
    readout.innerHTML = `<span class="text-accent">T+${pt.step}</span> · <span class="text-pos">P95 ${fmtUsd(pt.p95)}</span> · <strong>P50 ${fmtUsd(pt.p50)}</strong> · <span class="text-neg">P05 ${fmtUsd(pt.p05)}</span>`;
  });

  svg.addEventListener("mouseleave", () => {
    line?.classList.add("hidden");
    d95?.classList.add("hidden");
    d50?.classList.add("hidden");
    d05?.classList.add("hidden");
    readout.innerHTML = defaultHtml;
  });
}

function renderMonteCarloGrid(containerEl, mc, badgeEl = null) {
  if (!mc || !mc.available) {
    if (badgeEl) {
      badgeEl.className = "stamp stamp-muted";
      badgeEl.textContent = "DATA < 2 TRADES";
    }
    containerEl.innerHTML = `<div class="empty-box">${escapeHtml(mc?.reason || "Minimal 2 transaksi untuk Monte Carlo.")}</div>`;
    return;
  }
  if (badgeEl) {
    badgeEl.className = mc.prob_profit_pct >= 55 ? "stamp stamp-pos" : "stamp stamp-tech";
    badgeEl.textContent = `${mc.simulations} SIMS · ${mc.trades_per_path} TRADES`;
  }
  const medCls = mc.median_return_pct >= 0 ? "text-pos" : "text-neg";
  const p05Cls = mc.p05_return_pct >= 0 ? "text-pos" : "text-neg";
  const ruinCls = mc.prob_ruin_pct > 5 ? "text-neg" : "text-pos";

  const minR = Math.min(-30, mc.p05_return_pct);
  const maxR = Math.max(30, mc.p95_return_pct);
  const span = Math.max(1, maxR - minR);
  const leftPct = Math.max(0, Math.min(100, ((mc.p05_return_pct - minR) / span) * 100));
  const rightPct = Math.max(0, Math.min(100, ((mc.p95_return_pct - minR) / span) * 100));
  const medPct = Math.max(0, Math.min(100, ((mc.median_return_pct - minR) / span) * 100));

  containerEl.innerHTML = `
    <div class="mc-grid">
      <div class="mc-item"><span>Median Return (P50)</span><strong class="mono ${medCls}">${fmtPct(mc.median_return_pct)}</strong></div>
      <div class="mc-item"><span>Median Final Equity</span><strong class="mono">${fmtUsd(mc.median_final_equity)}</strong></div>
      <div class="mc-item"><span>Worst-Case 5% (VaR)</span><strong class="mono ${p05Cls}">${fmtUsd(mc.p05_final_equity)} (${fmtPct(mc.p05_return_pct)})</strong></div>
      <div class="mc-item"><span>Best-Case 95%</span><strong class="mono text-pos">${fmtUsd(mc.p95_final_equity)} (${fmtPct(mc.p95_return_pct)})</strong></div>
      <div class="mc-item"><span>95% Max Drawdown</span><strong class="mono text-neg">-${Number(mc.p95_max_drawdown_pct).toFixed(2)}%</strong></div>
      <div class="mc-item"><span>Prob. Profit / Ruin</span><strong class="mono"><span class="text-pos">${mc.prob_profit_pct}%</span> / <span class="${ruinCls}">${mc.prob_ruin_pct}%</span></strong></div>
    </div>
    <div class="mc-range-bar">
      <div class="mc-range-labels mono">
        <span>P05: ${fmtPct(mc.p05_return_pct)}</span>
        <span class="text-accent">MEDIAN (P50): ${fmtPct(mc.median_return_pct)}</span>
        <span>P95: ${fmtPct(mc.p95_return_pct)}</span>
      </div>
      <div class="mc-range-track">
        <div class="mc-range-band" style="left:${leftPct.toFixed(1)}%; width:${Math.max(2, rightPct - leftPct).toFixed(1)}%;"></div>
        <div class="mc-range-median" style="left:${medPct.toFixed(1)}%;"></div>
      </div>
    </div>
    ${buildMonteCarloFanSvg(mc)}
  `;
  attachMonteCarloHover(containerEl, mc);
}

function _groupObSide(levels, step, isAsk) {
  const arr = Array.isArray(levels) ? levels : [];
  if (!step || step <= 0) {
    return arr.slice(0, 6);
  }
  const buckets = new Map();
  for (const lv of arr) {
    const px = Number(lv.price || 0);
    const qty = Number(lv.qty || 0);
    if (px <= 0 || qty <= 0) continue;
    const grp = isAsk ? Math.ceil(px / step) * step : Math.floor(px / step) * step;
    const key = Number(grp.toFixed(6));
    const cur = buckets.get(key) || { price: key, qty: 0, usd: 0 };
    cur.qty += qty;
    cur.usd += px * qty;
    buckets.set(key, cur);
  }
  const list = Array.from(buckets.values());
  list.sort((a, b) => (isAsk ? a.price - b.price : b.price - a.price));
  return list.slice(0, 6);
}

function fmtObQty(q) {
  const n = Number(q || 0);
  if (n >= 1000) return n.toFixed(1);
  if (n >= 10) return n.toFixed(2);
  if (n >= 1) return n.toFixed(3);
  return n.toFixed(4);
}

function fillManualLimitPrice(px) {
  const num = Number(px);
  if (!Number.isFinite(num) || num <= 0) return;
  const modeSel = $("manualOrderMode");
  const limInp = $("manualLimitPrice");
  if (modeSel && modeSel.value !== "LIMIT_GTC") modeSel.value = "LIMIT";
  if (limInp) {
    limInp.classList.remove("hidden");
    limInp.value = String(num);
  }
  toast(`Limit Price diset ke ${fmtPrice(num)} — klik Preview SL/TP atau Open Posisi.`, "info");
}

function renderMiniOrderBook(ob, scan = null) {
  const asksEl = $("obAsksList");
  const bidsEl = $("obBidsList");
  if (!asksEl || !bidsEl) return;

  if (ob && (ob.bids?.length || ob.asks?.length)) {
    state.latestOrderbook = ob;
    const step = Number(state.obTickGroup || 0);
    const rawAsks = _groupObSide(ob.asks, step, true);
    const asks = rawAsks.slice().reverse();
    const bids = _groupObSide(ob.bids, step, false);
    const maxUsd = Math.max(
      1,
      ...asks.map((x) => Number(x.usd || 0)),
      ...bids.map((x) => Number(x.usd || 0))
    );
    const nextAsks = new Map();
    const nextBids = new Map();
    const cur = state.quoteMeta[ob.symbol]?.quoteCurrency || inferQuoteCurrency(ob.symbol || state.selectedSymbol);

    asksEl.innerHTML = asks
      .map((lv) => {
        const key = String(lv.price);
        nextAsks.set(key, Number(lv.qty || 0));
        const prevQty = state.prevObAsks.get(key);
        const flashCls =
          prevQty == null
            ? "ob-flash-down"
            : lv.qty > prevQty * 1.005
            ? "ob-flash-down"
            : lv.qty < prevQty * 0.995
            ? "ob-flash-up"
            : "";
        const pct = Math.min(100, (Number(lv.usd || 0) / maxUsd) * 100);
        return `<div class="ob-row ${flashCls}" data-ob-px="${lv.price}" title="Klik untuk pakai sebagai Limit Price"><div class="ob-bar ob-bar-ask" style="width:${pct.toFixed(1)}%"></div><span class="text-neg">${fmtPrice(lv.price, cur)}</span><span class="num">${fmtObQty(lv.qty)}</span><span class="num text-muted">${fmtCompactUsd(lv.usd)}</span></div>`;
      })
      .join("");

    bidsEl.innerHTML = bids
      .map((lv) => {
        const key = String(lv.price);
        nextBids.set(key, Number(lv.qty || 0));
        const prevQty = state.prevObBids.get(key);
        const flashCls =
          prevQty == null
            ? "ob-flash-up"
            : lv.qty > prevQty * 1.005
            ? "ob-flash-up"
            : lv.qty < prevQty * 0.995
            ? "ob-flash-down"
            : "";
        const pct = Math.min(100, (Number(lv.usd || 0) / maxUsd) * 100);
        return `<div class="ob-row ${flashCls}" data-ob-px="${lv.price}" title="Klik untuk pakai sebagai Limit Price"><div class="ob-bar ob-bar-bid" style="width:${pct.toFixed(1)}%"></div><span class="text-pos">${fmtPrice(lv.price, cur)}</span><span class="num">${fmtObQty(lv.qty)}</span><span class="num text-muted">${fmtCompactUsd(lv.usd)}</span></div>`;
      })
      .join("");

    state.prevObAsks = nextAsks;
    state.prevObBids = nextBids;

    const sprPct = Number(ob.spread_pct || 0) * 100;
    const sprBadge = $("obSpreadBadge");
    if (sprBadge) {
      const isSyn = Boolean(ob.is_synthetic);
      sprBadge.textContent = isSyn ? `SIM · ${sprPct.toFixed(3)}%` : `SPR ${sprPct.toFixed(3)}%`;
      sprBadge.title = isSyn ? `Sumber: ${ob.source || "SYNTHETIC"} (bukan L2 bursa langsung)` : `Sumber: ${ob.source || "LIVE"}`;
      sprBadge.className = `stamp ${isSyn ? "stamp-warn" : sprPct > 0.35 ? "stamp-neg" : sprPct > 0.15 ? "stamp-warn" : "stamp-pos"}`;
    }
    if ($("mktSpreadTop")) $("mktSpreadTop").textContent = `${sprPct.toFixed(3)}%`;
    if ($("obMidPrice")) $("obMidPrice").textContent = fmtPrice(ob.mid_price, cur);
    const obi = Number(ob.obi || 0);
    const obiEl = $("obObiText");
    if (obiEl) {
      obiEl.textContent = `OBI ${obi >= 0 ? "+" : ""}${obi.toFixed(2)}`;
      obiEl.className = obi > 0.1 ? "text-pos" : obi < -0.1 ? "text-neg" : "text-muted";
    }
    if ($("obBidDepth")) $("obBidDepth").textContent = fmtCompactUsd(ob.bid_depth_usd);
    if ($("obAskDepth")) $("obAskDepth").textContent = fmtCompactUsd(ob.ask_depth_usd);
    const bidShare = Math.max(5, Math.min(95, ((obi + 1) / 2) * 100));
    if ($("obObiFill")) $("obObiFill").style.width = `${bidShare.toFixed(1)}%`;
  } else if (!state.latestOrderbook) {
    asksEl.innerHTML = `<div class="text-muted small">Memuat order book...</div>`;
    bidsEl.innerHTML = "";
  }

  // Quant signal summary (Bayesian + EV/Kelly + Vetting + Crew)
  if (!scan && ob && !scan?._keepQuant) {
    // When called solely on WS orderbook_update tick, preserve existing Quant Signal labels
    if (arguments.length === 1) return;
  }
  const bayesEl = $("qBayesVal");
  const evEl = $("qEvVal");
  const vetEl = $("qVetVal");
  const crewEl = $("qCrewVal");
  if (scan && scan.bayesian) {
    const b = scan.bayesian;
    const priorPct = (Number(b.prior_prob || 0) * 100).toFixed(1);
    const postPct = (Number(b.posterior_prob || 0) * 100).toFixed(1);
    if (bayesEl) {
      bayesEl.textContent = `${priorPct}% → ${postPct}%`;
      bayesEl.className = Number(b.prob_delta || 0) >= 0 ? "text-pos" : "text-neg";
    }
  } else if (bayesEl) {
    bayesEl.textContent = "AWAITING SCAN";
    bayesEl.className = "text-muted";
  }

  if (scan && scan.ev_evaluation) {
    const ev = scan.ev_evaluation;
    const evPct = Number(ev.expected_value_pct || 0);
    if (evEl) {
      evEl.textContent = `${evPct >= 0 ? "+" : ""}${evPct.toFixed(2)}% · ${Number(ev.kelly_size_multiplier || 1).toFixed(2)}x`;
      evEl.className = ev.approved ? "text-pos" : "text-neg";
    }
  } else if (evEl) {
    evEl.textContent = "--";
    evEl.className = "text-muted";
  }

  if (scan && scan.vetting) {
    const v = scan.vetting;
    const mq = scan.model_quality;
    const mqBlocked = mq && mq.passed === false;
    if (vetEl) {
      vetEl.textContent = mqBlocked ? "AUC BLOCKED" : (v.passed ? "PASSED" : "BLOCKED");
      vetEl.className = !mqBlocked && v.passed ? "text-pos" : "text-neg";
      vetEl.title = mqBlocked ? (mq.reason || "") : (v.summary || "");
    }
  } else if (vetEl) {
    vetEl.textContent = "--";
    vetEl.className = "text-muted";
  }

  if (crewEl) {
    crewEl.textContent = scan?.crew_strategy || "--";
    crewEl.className = scan?.crew_strategy ? "text-accent" : "text-muted";
  }
}

function _buildTradeRowHtml(t, cur, flashCls = "") {
  const isBuy = String(t.side || "BUY").toUpperCase() !== "SELL";
  const pxCls = isBuy ? "text-pos" : "text-neg";
  return `<div class="tape-row-trade ${flashCls}" data-trade-px="${t.price}" title="Klik untuk isi Limit Price"><span class="text-muted">${escapeHtml(t.time_str || "--")}</span><span class="${pxCls}">${fmtPrice(t.price, cur)}</span><span class="num">${fmtObQty(t.qty)}</span></div>`;
}

function renderRecentTrades(trades, symbol = state.selectedSymbol) {
  const list = $("obRecentTradesList");
  if (!list) return;
  const arr = Array.isArray(trades) ? trades.slice(0, 24) : [];
  state.recentTrades = arr;
  if (!arr.length) {
    list.innerHTML = `<div class="text-muted small">Menunggu tape trade...</div>`;
    return;
  }
  const cur = state.quoteMeta[symbol]?.quoteCurrency || inferQuoteCurrency(symbol);
  const simBanner = arr[0]?.is_synthetic
    ? `<div class="text-muted small" style="padding:2px 6px;border-bottom:1px solid rgba(255,255,255,0.06);">Tape simulasi (non-live)</div>`
    : "";
  list.innerHTML = simBanner + arr.map((t) => _buildTradeRowHtml(t, cur)).join("");
}

function prependMarketTrade(tradeItem) {
  const list = $("obRecentTradesList");
  if (!list || !tradeItem) return;
  const cur = state.quoteMeta[tradeItem.symbol]?.quoteCurrency || inferQuoteCurrency(tradeItem.symbol);
  const flashCls = String(tradeItem.side || "BUY").toUpperCase() === "SELL" ? "tape-flash-sell" : "tape-flash-buy";
  const emptyBox = list.querySelector(".empty-cell, .text-muted.small");
  if (emptyBox && list.children.length === 1 && !emptyBox.dataset?.tradePx) {
    list.innerHTML = "";
  }
  const wrap = document.createElement("div");
  wrap.innerHTML = _buildTradeRowHtml(tradeItem, cur, flashCls);
  const rowEl = wrap.firstElementChild;
  if (rowEl) {
    list.prepend(rowEl);
    while (list.children.length > 24) {
      list.lastElementChild?.remove();
    }
  }
}

function renderMarket24hStats(stats, symbol = state.selectedSymbol) {
  if (!stats) return;
  const cur = state.quoteMeta[symbol]?.quoteCurrency || inferQuoteCurrency(symbol);
  if (stats.high_24h != null && $("mkt24hHigh")) $("mkt24hHigh").textContent = fmtPrice(stats.high_24h, cur);
  if (stats.low_24h != null && $("mkt24hLow")) $("mkt24hLow").textContent = fmtPrice(stats.low_24h, cur);
  if (stats.volume_24h_usd != null && $("mkt24hVol")) {
    $("mkt24hVol").textContent = Number(stats.volume_24h_usd) > 0 ? fmtCompactUsd(stats.volume_24h_usd) : "--";
  }
  const chgBadge = $("ticker24hChg");
  if (chgBadge && stats.change_24h_pct != null) {
    const chg = Number(stats.change_24h_pct);
    chgBadge.textContent = fmtPct(chg);
    chgBadge.className = `stamp ${chg >= 0 ? "stamp-pos" : "stamp-neg"}`;
  }
}

function renderChartCrosshairHud(bar) {
  const hud = $("chartCrosshairHud");
  if (!hud) return;
  if (!bar || !Number.isFinite(bar.close)) {
    hud.textContent = "O -- · H -- · L -- · C -- · V --";
    return;
  }
  const cur = state.quoteMeta[state.selectedSymbol]?.quoteCurrency || inferQuoteCurrency(state.selectedSymbol);
  const o = Number(bar.open ?? bar.close);
  const h = Number(bar.high ?? bar.close);
  const l = Number(bar.low ?? bar.close);
  const c = Number(bar.close);
  const v = Number(bar.volume ?? 0);
  const chg = o > 0 ? ((c - o) / o) * 100 : 0;
  const cls = c >= o ? "text-pos" : "text-neg";
  hud.innerHTML = `O <strong>${fmtPrice(o, cur)}</strong> · H <strong>${fmtPrice(h, cur)}</strong> · L <strong>${fmtPrice(l, cur)}</strong> · C <strong class="${cls}">${fmtPrice(c, cur)}</strong> (<span class="${cls}">${fmtPct(chg)}</span>) · V <strong>${v.toLocaleString("en-US", { maximumFractionDigits: 2 })}</strong>`;
}

function syncPositionPriceLines() {
  const series = state.charts.candleSeries;
  if (!series) return;
  for (const pl of state.posPriceLines) {
    try {
      series.removePriceLine(pl);
    } catch {
      // ignore stale handle
    }
  }
  state.posPriceLines = [];
  if (!($("chkChartPosLines")?.checked ?? true)) return;
  const addLine = (price, color, title, style = LightweightCharts.LineStyle.Dashed) => {
    const px = Number(price || 0);
    if (!Number.isFinite(px) || px <= 0) return;
    state.posPriceLines.push(
      series.createPriceLine({
        price: px,
        color,
        lineWidth: 1,
        lineStyle: style,
        axisLabelVisible: true,
        title,
      })
    );
  };
  const pos = (state.summary?.positions || []).find((p) => p.symbol === state.selectedSymbol);
  if (pos) {
    addLine(pos.entry_price, PALETTE.tech, `ENTRY ${pos.side}`, LightweightCharts.LineStyle.Solid);
    addLine(pos.stop_loss, PALETTE.neg, "SL");
    if (!pos.tp1_hit && Number(pos.tp1_price || 0) > 0) {
      addLine(pos.tp1_price, PALETTE.accent, "TP1", LightweightCharts.LineStyle.Dotted);
    }
    addLine(pos.take_profit, PALETTE.pos, "TP2");
    if (Number(pos.liquidation_price || 0) > 0) {
      addLine(pos.liquidation_price, "#F43F5E", "LIQ", LightweightCharts.LineStyle.Dotted);
    }
  }
  const openOrders = (state.summary?.open_orders || []).filter(
    (o) => o.symbol === state.selectedSymbol && String(o.status || "OPEN").toUpperCase() === "OPEN"
  );
  for (const ord of openOrders) {
    addLine(ord.limit_price, "#38BDF8", `GTC ${ord.side}`, LightweightCharts.LineStyle.Dotted);
  }
  const alerts = (state.summary?.price_alerts || []).filter(
    (a) => a.symbol === state.selectedSymbol && !a.triggered
  );
  for (const al of alerts) {
    addLine(al.target_price, PALETTE.accent, `ALERT ${al.condition === "BELOW" ? "<=" : ">="}`, LightweightCharts.LineStyle.Dashed);
  }
}

function updateLiveCandleBar(symbol, price, tradeQty = 0) {
  if (symbol !== state.selectedSymbol || !state.charts.candleSeries || !state.lastCandle) return;
  const px = Number(price || 0);
  if (!Number.isFinite(px) || px <= 0) return;
  const tfSec = TIMEFRAME_SEC[state.selectedTimeframe] || 3600;
  const nowSec = Math.floor(Date.now() / 1000);
  const bucketTime = Math.floor(nowSec / tfSec) * tfSec;
  let bar;
  if (bucketTime > state.lastCandle.time) {
    bar = {
      time: bucketTime,
      open: state.lastCandle.close,
      high: Math.max(state.lastCandle.close, px),
      low: Math.min(state.lastCandle.close, px),
      close: px,
      volume: Number(tradeQty || 0),
    };
  } else {
    bar = {
      time: state.lastCandle.time,
      open: state.lastCandle.open,
      high: Math.max(state.lastCandle.high, px),
      low: Math.min(state.lastCandle.low, px),
      close: px,
      volume: Number(state.lastCandle.volume || 0) + Number(tradeQty || 0),
    };
  }
  state.lastCandle = bar;
  state.candleByTime.set(bar.time, bar);
  try {
    state.charts.candleSeries.update({
      time: bar.time,
      open: bar.open,
      high: bar.high,
      low: bar.low,
      close: bar.close,
    });
    if (state.charts.volumeSeries) {
      state.charts.volumeSeries.update({
        time: bar.time,
        value: bar.volume,
        color: bar.close >= bar.open ? "rgba(22, 199, 132, 0.22)" : "rgba(234, 67, 89, 0.22)",
      });
    }
  } catch {
    // ignore timestamp mismatch during rapid TF switch
  }
  renderChartCrosshairHud(bar);
}

function updateChartBarCountdown() {
  const el = $("chartBarCountdown");
  if (!el) return;
  const tf = state.selectedTimeframe || "1h";
  if (tf === "1s") {
    el.textContent = "1s LIVE";
    return;
  }
  const tfSec = TIMEFRAME_SEC[tf] || 3600;
  const nowSec = Math.floor(Date.now() / 1000);
  const rem = Math.max(1, tfSec - (nowSec % tfSec));
  if (rem >= 86400) {
    const d = Math.floor(rem / 86400);
    const h = Math.floor((rem % 86400) / 3600);
    el.textContent = `${d}d ${String(h).padStart(2, "0")}h`;
  } else if (rem >= 3600) {
    const h = Math.floor(rem / 3600);
    const m = Math.floor((rem % 3600) / 60);
    const s = rem % 60;
    el.textContent = `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
  } else {
    const m = Math.floor(rem / 60);
    const s = rem % 60;
    el.textContent = `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
  }
}

function renderQuantTelemetry(qt) {
  if (!qt) return;

  // 1. Decision Funnel
  const funnel = qt.funnel;
  const funnelEl = $("decisionFunnelBar");
  if (funnel && funnelEl) {
    const stages = funnel.stages || [];
    const maxSess = Math.max(1, ...stages.map((st) => Number(st.session || 0)));
    if ($("funnelCyclesBadge")) $("funnelCyclesBadge").textContent = `${funnel.cycles_count || 0} SIKLUS`;
    if ($("funnelPassBadge")) {
      const pr = Number(funnel.pass_rate_pct || 0);
      $("funnelPassBadge").textContent = `PASS: ${pr.toFixed(1)}%`;
    }
    funnelEl.innerHTML = stages
      .map((st) => {
        const w = Math.max(st.session > 0 ? 8 : 0, Math.min(100, (Number(st.session || 0) / maxSess) * 100));
        const isExec = st.key === "executed";
        return `
          <div class="funnel-step ${isExec ? "is-exec" : ""}">
            <span class="funnel-step-label mono">${escapeHtml(st.label)}</span>
            <strong class="funnel-step-val mono">${Number(st.session || 0)}</strong>
            <span class="funnel-step-sub mono">SIKLUS: ${Number(st.last_cycle || 0)}</span>
            <div class="funnel-step-bar"><div class="funnel-step-fill" style="width:${w.toFixed(1)}%"></div></div>
          </div>
        `;
      })
      .join("");

    const rejRow = $("funnelRejectionsRow");
    const rejEntries = Object.entries(funnel.rejections || {});
    if (rejRow) {
      if (rejEntries.length) {
        rejRow.classList.remove("hidden");
        rejRow.innerHTML =
          `<span class="text-muted">PENOLAKAN SESI:</span>` +
          rejEntries
            .slice(0, 6)
            .map(([k, v]) => `<span class="stamp stamp-warn">${escapeHtml(k)}: ${v}</span>`)
            .join("");
      } else {
        rejRow.classList.add("hidden");
      }
    }
  }

  // 2. Pipeline Status Strip
  const pipeEl = $("pipelineStripGrid");
  if (pipeEl && Array.isArray(qt.pipeline_status)) {
    pipeEl.innerHTML = qt.pipeline_status
      .map((m) => {
        const st = String(m.status || "IDLE").toUpperCase();
        const stCls =
          st === "OK" ? "stamp-pos" : st === "BLOCKED" ? "stamp-neg" : st === "WARN" ? "stamp-warn" : "stamp-muted";
        return `
          <div class="pipe-cell">
            <div class="pipe-head">
              <span class="pipe-name mono">${escapeHtml(m.label)}</span>
              <span class="stamp ${stCls}">${escapeHtml(st)}</span>
            </div>
            <div class="pipe-detail mono" title="${escapeHtml(m.detail)}">${escapeHtml(m.symbol)} · ${escapeHtml(m.detail)}</div>
          </div>
        `;
      })
      .join("");
  }

  // 3. Living Multi-Strategy Crew Units (9 animated cybernetic operatives)
  const crewEl = $("strategyCrewGrid");
  if (crewEl && Array.isArray(qt.strategy_crew)) {
    const activeCnt = qt.strategy_crew.filter((c) => c.status === "ACTIVE").length;
    if ($("crewActiveBadge")) {
      $("crewActiveBadge").textContent = `${activeCnt}/${qt.strategy_crew.length} CREW ACTIVE`;
      $("crewActiveBadge").className = `stamp ${activeCnt === qt.strategy_crew.length ? "stamp-pos" : "stamp-warn"}`;
    }
    if (window.OctaviqCrewAnim) {
      window.OctaviqCrewAnim.renderInto(crewEl, qt.strategy_crew, {
        escapeHtml,
        fmtUsd,
        onInspect: (crewObj) => {
          if (window.AegisAudio) window.AegisAudio.play("ping");
          if (state.sentinel) {
            state.sentinel.triggerActivity("AI_VALIDATING", {
              symbol: (crewObj.holding_symbols && crewObj.holding_symbols[0]) || (crewObj.watching_symbols && crewObj.watching_symbols[0]) || "",
              note: `${crewObj.name} · ${crewObj.status}`,
              targetSelector: "#crewPipelinePane",
            });
          }
          toast(
            `${crewObj.name} [${crewObj.status}] — Sleeve ${crewObj.sleeve_weight_pct}% · SL×${crewObj.sl_mult_factor} · TP×${crewObj.tp_mult_factor} · ${crewObj.health_note || crewObj.role}`,
            crewObj.status === "PAUSED" ? "err" : "info"
          );
        },
      });
    } else {
      crewEl.innerHTML = qt.strategy_crew
        .map((c) => {
          const stCls = c.status === "ACTIVE" ? "stamp-pos" : c.status === "THROTTLED" ? "stamp-warn" : "stamp-neg";
          const pnlCls = Number(c.total_pnl || 0) >= 0 ? "text-pos" : "text-neg";
          const tags =
            (c.holding_symbols && c.holding_symbols.length
              ? `HOLD: ${c.holding_symbols.join(", ")}`
              : c.watching_symbols && c.watching_symbols.length
              ? `WATCH: ${c.watching_symbols.join(", ")}`
              : "SCANNING");
          const isHolding = Number(c.open_positions || 0) > 0;
          const holdLed = isHolding ? `<i class="crew-live-led" aria-hidden="true"></i>` : "";
          return `
            <div class="crew-card ${isHolding ? "is-holding" : ""}">
              <div class="crew-card-top">
                <div>
                  <div class="crew-name mono">${holdLed}${escapeHtml(c.name)}</div>
                  <div class="crew-role">${escapeHtml(c.role)}</div>
                </div>
                <span class="stamp ${stCls}">${escapeHtml(c.status)}</span>
              </div>
              <div class="crew-stats mono">
                <div class="crew-stat-cell"><span>SLEEVE</span><strong>${c.sleeve_weight_pct}%</strong></div>
                <div class="crew-stat-cell"><span>WIN RATE</span><strong>${Number(c.win_rate_pct || 0).toFixed(0)}%</strong></div>
                <div class="crew-stat-cell"><span>REALIZED</span><strong class="${pnlCls}">${Number(c.total_pnl || 0) >= 0 ? "+" : ""}${fmtUsd(c.total_pnl)}</strong></div>
              </div>
              <div class="crew-foot mono">
                <span>${c.trades} TRADES · SL×${c.sl_mult_factor ?? 1} TP×${c.tp_mult_factor ?? 1}</span>
                <span class="text-accent">${escapeHtml(tags)}</span>
              </div>
            </div>
          `;
        })
        .join("");
    }
  }

  // 4. Equity Milestones & Drawdown Safety Buffer
  const ms = qt.equity_milestones;
  const msEl = $("equityMilestonesBox");
  if (ms && msEl) {
    if ($("milestoneMultBadge")) {
      $("milestoneMultBadge").textContent = `${Number(ms.current_multiple || 1).toFixed(2)}x`;
      $("milestoneMultBadge").className = `stamp ${ms.current_multiple >= 1 ? "stamp-pos" : "stamp-warn"}`;
    }
    const nodesHtml = (ms.milestones || [])
      .map(
        (n) => `
        <div class="ms-node mono ${n.reached ? "reached" : ""}">
          <span class="small ${n.reached ? "text-pos" : "text-muted"}">${escapeHtml(n.label)} ${n.reached ? "✓" : ""}</span>
          <strong>${fmtUsd(n.target_equity)}</strong>
        </div>
      `
      )
      .join("");
    msEl.innerHTML = `
      <div class="milestone-wrap">
        <div class="milestone-top mono">
          <span>TARGET BERIKUTNYA: <strong class="text-pos">${ms.next_target_multiple}x (${fmtUsd(ms.next_target_equity)})</strong></span>
          <span class="text-muted">SISA: ${fmtUsd(ms.amount_to_next)} · PROGRES ${ms.progress_to_next_pct}%</span>
        </div>
        <div class="ms-bar-track"><div class="ms-bar-fill" style="width:${Number(ms.progress_to_next_pct || 0).toFixed(1)}%"></div></div>
        <div class="milestone-track-row">${nodesHtml}</div>
        <div class="milestone-top mono" style="padding-top:4px;">
          <span class="text-muted">DRAWDOWN SAFETY BUFFER: <strong class="${ms.drawdown_budget_used_pct > 65 ? "text-neg" : "text-pos"}">-${ms.drawdown_pct}% / -${ms.max_drawdown_limit_pct}%</strong></span>
          <span class="text-muted">TERPAKAI ${ms.drawdown_budget_used_pct}%</span>
        </div>
        <div class="ms-bar-track"><div class="ms-bar-fill is-dd" style="width:${Number(ms.drawdown_budget_used_pct || 0).toFixed(1)}%"></div></div>
      </div>
    `;
  }

  // 5. Watchlist Correlation Matrix
  if (qt.correlation_matrix) {
    renderLiveCorrelationMatrix(qt.correlation_matrix);
  }
}

function renderCorrelationNetworkGraph(corr) {
  const wrap = $("liveCorrGraphWrap");
  if (!wrap) return;
  if (!corr || !corr.available || !corr.symbols?.length || corr.symbols.length < 2) {
    wrap.innerHTML = `<div class="empty-box">Minimal 2 koin watchlist diperlukan untuk peta jaringan korelasi &amp; sinyal.</div>`;
    return;
  }

  const syms = corr.symbols;
  const mat = corr.matrix || [];
  const warnThr = Number(corr.warn_threshold || 0.85);
  const n = syms.length;
  const w = 640;
  const h = 268;
  const cx = w / 2;
  const cy = h / 2;
  const rx = Math.min(220, 120 + n * 16);
  const ry = Math.min(96, 68 + n * 5);

  const scanMap = {};
  for (const sc of state.summary?.latest_scans || []) {
    if (sc?.symbol) scanMap[sc.symbol] = sc;
  }
  const openPosSet = new Set((state.summary?.positions || []).map((p) => p.symbol));

  // Equilibrium radial layout gently pulled closer for strongly correlated pairs
  const nodes = syms.map((sym, i) => {
    const angle = -Math.PI / 2 + (2 * Math.PI * i) / n;
    return {
      idx: i,
      sym,
      short: sym.replace("/USDT", ""),
      x: cx + Math.cos(angle) * rx,
      y: cy + Math.sin(angle) * ry,
      scan: scanMap[sym] || null,
      isOpen: openPosSet.has(sym),
    };
  });

  // 12 lightweight deterministic spring-attraction iterations (no continuous 60fps loop!)
  for (let step = 0; step < 12; step++) {
    for (let i = 0; i < n; i++) {
      for (let j = i + 1; j < n; j++) {
        const rVal = Number(mat[i]?.[j] || 0);
        const dx = nodes[j].x - nodes[i].x;
        const dy = nodes[j].y - nodes[i].y;
        const dist = Math.hypot(dx, dy) || 1;
        const targetDist = Math.max(92, (1.15 - Math.abs(rVal) * 0.52) * 195);
        const force = ((dist - targetDist) / dist) * 0.035;
        nodes[i].x = Math.max(76, Math.min(w - 76, nodes[i].x + dx * force));
        nodes[i].y = Math.max(46, Math.min(h - 46, nodes[i].y + dy * force));
        nodes[j].x = Math.max(76, Math.min(w - 76, nodes[j].x - dx * force));
        nodes[j].y = Math.max(46, Math.min(h - 46, nodes[j].y - dy * force));
      }
    }
  }

  const edgesHtml = [];
  const pillsHtml = [];
  for (let i = 0; i < n; i++) {
    for (let j = i + 1; j < n; j++) {
      const rVal = Number(mat[i]?.[j] || 0);
      const absR = Math.abs(rVal);
      const isWarn = absR >= warnThr;
      const stroke = isWarn ? "var(--neg)" : absR >= 0.6 ? "var(--tech)" : "var(--pos)";
      const strokeW = (1.1 + absR * 2.6).toFixed(2);
      const op = (0.32 + absR * 0.58).toFixed(2);
      const mx = ((nodes[i].x + nodes[j].x) / 2).toFixed(1);
      const my = ((nodes[i].y + nodes[j].y) / 2).toFixed(1);
      edgesHtml.push(
        `<line class="corr-edge ${isWarn ? "is-warn-edge" : ""}" data-pair="${i}-${j}" x1="${nodes[i].x.toFixed(1)}" y1="${nodes[i].y.toFixed(1)}" x2="${nodes[j].x.toFixed(1)}" y2="${nodes[j].y.toFixed(1)}" stroke="${stroke}" stroke-width="${strokeW}" opacity="${op}" />`
      );
      pillsHtml.push(
        `<g class="corr-edge-pill" data-pair="${i}-${j}">
          <rect x="${(Number(mx) - 17).toFixed(1)}" y="${(Number(my) - 8).toFixed(1)}" width="34" height="16" rx="3" fill="var(--bg-pane)" stroke="${stroke}" stroke-width="0.9" />
          <text x="${mx}" y="${(Number(my) + 3.2).toFixed(1)}" text-anchor="middle" fill="${isWarn ? "var(--neg)" : "var(--ink-secondary)"}" font-size="9" font-weight="600" font-family="var(--font-mono)">${rVal.toFixed(2)}</text>
        </g>`
      );
    }
  }

  const nodesHtml = nodes
    .map((nd) => {
      const sig = String(nd.scan?.signal || "HOLD").toUpperCase();
      const ringColor = sig === "BUY" ? "var(--pos)" : sig === "SELL" ? "var(--neg)" : "var(--accent)";
      const r = nd.isOpen ? 26 : 22;
      const probTxt = nd.scan?.prob_up != null ? `${(Number(nd.scan.prob_up) * 100).toFixed(0)}%` : "--";
      const halo = nd.isOpen
        ? `<circle class="corr-node-halo" cx="${nd.x.toFixed(1)}" cy="${nd.y.toFixed(1)}" r="${r + 7}" fill="none" stroke="var(--pos)" stroke-width="1.5" />`
        : "";
      return `
        <g class="corr-node" data-idx="${nd.idx}" tabindex="0">
          ${halo}
          <circle cx="${nd.x.toFixed(1)}" cy="${nd.y.toFixed(1)}" r="${r}" fill="var(--bg-pane)" stroke="${ringColor}" stroke-width="${nd.isOpen ? 2.4 : 1.8}" />
          <text x="${nd.x.toFixed(1)}" y="${(nd.y - 2).toFixed(1)}" text-anchor="middle" fill="var(--ink-primary)" font-size="10.5" font-weight="700" font-family="var(--font-mono)">${escapeHtml(nd.short)}</text>
          <text x="${nd.x.toFixed(1)}" y="${(nd.y + 10).toFixed(1)}" text-anchor="middle" fill="${ringColor}" font-size="8.5" font-weight="600" font-family="var(--font-mono)">${sig} ${probTxt}</text>
        </g>
      `;
    })
    .join("");

  wrap.innerHTML = `
    <div id="corrGraphHud" class="corr-graph-hud mono">
      <span>HOVER NODE UNTUK INSPEKSI SINYAL ML+BAYES &amp; KORELASI PAIR</span>
      <span><span class="text-pos">● BUY</span> · <span class="text-neg">● SELL / CORR >= ${warnThr}</span> · <span class="text-accent">● HOLD</span></span>
    </div>
    <svg id="corrNetworkSvg" class="corr-net-svg" viewBox="0 0 ${w} ${h}" role="img" aria-label="Peta Jaringan Korelasi Watchlist">
      ${edgesHtml.join("")}
      ${pillsHtml.join("")}
      ${nodesHtml}
    </svg>
  `;

  const svg = $("corrNetworkSvg");
  const hud = $("corrGraphHud");
  if (!svg || !hud) return;
  const defaultHud = hud.innerHTML;

  const focusNode = (idx) => {
    svg.classList.add("has-focus");
    const connected = new Set([idx]);
    svg.querySelectorAll(".corr-edge, .corr-edge-pill").forEach((el) => {
      const [a, b] = String(el.dataset.pair || "").split("-").map(Number);
      const hit = a === idx || b === idx;
      el.classList.toggle("is-focused", hit);
      if (hit) {
        connected.add(a);
        connected.add(b);
      }
    });
    svg.querySelectorAll(".corr-node").forEach((el) => {
      el.classList.toggle("is-focused", connected.has(Number(el.dataset.idx)));
    });
    const nd = nodes[idx];
    const row = mat[idx] || [];
    let maxPair = "--";
    let maxR = -1;
    row.forEach((v, j) => {
      if (j !== idx && Math.abs(Number(v)) > maxR) {
        maxR = Math.abs(Number(v));
        maxPair = `${syms[j].replace("/USDT", "")} (${Number(v).toFixed(2)})`;
      }
    });
    const sc = nd.scan;
    const evStr = sc?.ev_evaluation ? `EV ${Number(sc.ev_evaluation.expected_value_pct || 0) >= 0 ? "+" : ""}${Number(sc.ev_evaluation.expected_value_pct || 0).toFixed(2)}%` : "EV --";
    const crewStr = sc?.crew_strategy || "--";
    const pxStr = state.quoteMeta[nd.sym]?.price ? fmtPrice(state.quoteMeta[nd.sym].price) : (sc?.price ? fmtPrice(sc.price) : "--");
    hud.innerHTML = `<span><strong>${escapeHtml(nd.sym)}</strong> ${pxStr} · CREW <strong class="text-accent">${escapeHtml(crewStr)}</strong> · ${evStr}</span><span>KORELASI TERKUAT: <strong class="${maxR >= warnThr ? "text-neg" : "text-pos"}">${escapeHtml(maxPair)}</strong></span>`;
  };

  const clearFocus = () => {
    svg.classList.remove("has-focus");
    svg.querySelectorAll(".is-focused").forEach((el) => el.classList.remove("is-focused"));
    hud.innerHTML = defaultHud;
  };

  svg.querySelectorAll(".corr-node").forEach((el) => {
    const idx = Number(el.dataset.idx);
    el.addEventListener("mouseenter", () => focusNode(idx));
    el.addEventListener("focus", () => focusNode(idx));
    el.addEventListener("mouseleave", clearFocus);
    el.addEventListener("blur", clearFocus);
  });
}

function setPipelineScanningPulse(active) {
  $("pipelineStripGrid")?.classList.toggle("is-pulsing", Boolean(active));
  $("decisionFunnelBar")?.classList.toggle("is-pulsing", Boolean(active));
  if (active && window.OctaviqCrewAnim) {
    window.OctaviqCrewAnim.triggerCycleSweep();
  }
}

function flashPipelineResult(qt) {
  setPipelineScanningPulse(false);
  const pipeEl = $("pipelineStripGrid");
  if (!pipeEl || !qt?.pipeline_status) return;
  const cells = pipeEl.querySelectorAll(".pipe-cell");
  qt.pipeline_status.forEach((m, idx) => {
    const cell = cells[idx];
    if (!cell) return;
    cell.classList.remove("pipe-flash-pos", "pipe-flash-neg");
    void cell.offsetWidth;
    const st = String(m.status || "").toUpperCase();
    if (st === "OK") cell.classList.add("pipe-flash-pos");
    else if (st === "BLOCKED") cell.classList.add("pipe-flash-neg");
  });
}

function applyMotionPreference(reduced, persist = true) {
  const isReduced = Boolean(reduced);
  if (isReduced) {
    document.documentElement.setAttribute("data-motion", "reduced");
  } else {
    document.documentElement.removeAttribute("data-motion");
  }
  if (persist) {
    try {
      localStorage.setItem("octaviq_motion_reduced", isReduced ? "1" : "0");
    } catch {
      // ignore storage errors
    }
  }
  const btn = $("btnMotionToggle");
  if (btn) {
    btn.textContent = isReduced ? "MOTION: OFF" : "MOTION: ON";
    btn.classList.toggle("text-pos", !isReduced);
    btn.classList.toggle("text-muted", isReduced);
  }
  if (state.sentinel && typeof state.sentinel.setReducedMotion === "function") {
    state.sentinel.setReducedMotion(isReduced);
  }
}

function renderLiveCorrelationMatrix(corr) {
  renderCorrelationNetworkGraph(corr);
  const wrap = $("liveCorrWrap");
  const badge = $("liveCorrWarnBadge");
  if (!wrap) return;
  if (!corr || !corr.available || !corr.symbols?.length) {
    wrap.innerHTML = `<div class="empty-box">Minimal 2 koin watchlist dengan data historis diperlukan untuk menghitung matriks korelasi.</div>`;
    if (badge) {
      badge.textContent = "DATA < 2 PAIR";
      badge.className = "stamp stamp-muted";
    }
    return;
  }
  const syms = corr.symbols;
  const mat = corr.matrix || [];
  const highPairs = corr.high_corr_pairs || [];
  if (badge) {
    if (highPairs.length) {
      badge.textContent = `${highPairs.length} PAIR KORELASI TINGGI (>= ${corr.warn_threshold})`;
      badge.className = "stamp stamp-warn";
    } else {
      badge.textContent = `DIVERSIFIKASI SEHAT (< ${corr.warn_threshold})`;
      badge.className = "stamp stamp-pos";
    }
  }
  const head = `<tr><th>PAIR</th>${syms.map((s) => `<th class="num">${escapeHtml(s.replace("/USDT", ""))}</th>`).join("")}</tr>`;
  const rows = syms
    .map((s, i) => {
      const cells = (mat[i] || [])
        .map((val, j) => {
          const v = Number(val || 0);
          let style = "";
          if (i !== j) {
            if (v >= Number(corr.warn_threshold || 0.85)) {
              style = "background:var(--corr-neg-bg);color:var(--corr-neg-ink);font-weight:700;";
            } else if (v >= 0.6) {
              style = "background:var(--corr-mid-bg);color:var(--corr-mid-ink);";
            } else if (v <= 0.25) {
              style = "background:var(--corr-high-bg);color:var(--corr-high-ink);";
            }
          }
          return `<td class="mono num" style="${style}">${v.toFixed(2)}</td>`;
        })
        .join("");
      return `<tr><td><strong class="mono">${escapeHtml(s)}</strong></td>${cells}</tr>`;
    })
    .join("");
  const warnFoot = highPairs.length
    ? `<div class="funnel-rejections mono" style="padding:10px 14px;"><span class="text-muted">PERINGATAN CORRELATION GUARD:</span>${highPairs
        .map((p) => `<span class="stamp stamp-warn">${escapeHtml(p.pair_a)} ↔ ${escapeHtml(p.pair_b)} (${p.correlation.toFixed(2)})</span>`)
        .join("")}</div>`
    : "";
  wrap.innerHTML = `<table class="data-table"><thead>${head}</thead><tbody>${rows}</tbody></table>${warnFoot}`;
}

function renderBreakdownTable(tbodyEl, rows) {
  if (!rows || !rows.length) {
    tbodyEl.innerHTML = `<tr><td colspan="5" class="empty-cell">Belum ada transaksi selesai.</td></tr>`;
    return;
  }
  tbodyEl.innerHTML = rows
    .map((r) => {
      const cls = r.total_pnl >= 0 ? "text-pos" : "text-neg";
      return `
        <tr>
          <td><strong class="mono">${escapeHtml(r.label)}</strong></td>
          <td class="mono num">${r.trades}</td>
          <td class="mono num">${Number(r.win_rate_pct).toFixed(1)}%</td>
          <td class="mono num ${cls}">${r.total_pnl >= 0 ? "+" : ""}${fmtUsd(r.total_pnl)}</td>
          <td class="mono num ${cls}">${fmtPct(r.avg_pnl_pct)}</td>
        </tr>
      `;
    })
    .join("");
}

function renderSidebarWatchlist(watchlist, scans = []) {
  const el = $("sidebarWatchlist");
  if (!el) return;
  const scanMap = new Map((scans || []).map((s) => [s.symbol, s]));
  el.innerHTML = (watchlist || [])
    .map((sym) => {
      const scan = scanMap.get(sym);
      const q = state.quoteMeta[sym] || {};
      const activeCls = sym === state.selectedSymbol ? "active" : "";
      const priceVal = scan?.price ?? q.price;
      const quoteCur = q.quoteCurrency || inferQuoteCurrency(sym, scan);
      const badgeText = q.badge || inferInstrumentBadge(sym, scan);
      const priceText = priceVal ? fmtPrice(priceVal, quoteCur) : "SYNCING...";
      const sig = scan?.signal;
      let rightHtml = "";
      if (sig) {
        const sCls = sig === "BUY" ? "stamp-pos" : sig === "SELL" ? "stamp-neg" : "stamp-muted";
        rightHtml = `<span class="stamp ${sCls}">${escapeHtml(sig)}</span>`;
      } else if (q.changePct != null) {
        const cCls = q.changePct >= 0 ? "text-pos" : "text-neg";
        rightHtml = `<span class="watch-chg mono ${cCls}">${fmtPct(q.changePct)}</span>`;
      } else {
        rightHtml = `<span class="watch-chg mono text-muted">··</span>`;
      }
      return `
        <button type="button" class="watch-row ${activeCls}" data-watch-sym="${escapeHtml(sym)}">
          <div class="watch-left">
            <div class="watch-sym-line">
              <span class="watch-sym mono">${escapeHtml(sym)}</span>
              <span class="watch-badge mono">${escapeHtml(badgeText)}</span>
            </div>
            <span class="watch-price mono">${priceText}</span>
          </div>
          <div class="watch-right">${rightHtml}</div>
        </button>
      `;
    })
    .join("");

  el.querySelectorAll(".watch-row").forEach((btn) => {
    btn.addEventListener("click", () => {
      const sym = btn.dataset.watchSym;
      $("chartSymbol").value = sym;
      if (state.sentinel && typeof state.sentinel.summonTo === "function") {
        const r = btn.getBoundingClientRect();
        state.sentinel.summonTo(r.right + 18, r.top + r.height * 0.5, sym, 3200);
      }
      if (state.activeTab !== "live") {
        switchTab("live");
      }
      loadMarketChart();
      loadNews();
    });
  });
}

async function hydrateWatchlistQuotes(watchlist) {
  const targets = (watchlist || []).filter((sym) => sym !== state.selectedSymbol && !state.quoteMeta[sym]?.price);
  if (!targets.length) return;
  await Promise.allSettled(
    targets.map(async (sym) => {
      try {
        const data = await apiFetch(
          `/api/market?symbol=${encodeURIComponent(sym)}&timeframe=${encodeURIComponent(state.selectedTimeframe)}&limit=80`
        );
        const close = data.technicals?.close;
        const chg = computeCandleDeltaPct(data.candles);
        if (close) {
          state.quoteMeta[sym] = {
            price: close,
            changePct: chg,
            badge: data.instrument?.badge || inferInstrumentBadge(sym),
            quoteCurrency: data.instrument?.quote_currency || inferQuoteCurrency(sym),
          };
        }
      } catch {
        // silent background quote hydration failure
      }
    })
  );
  renderSidebarWatchlist(state.summary?.watchlist || watchlist, state.summary?.latest_scans || []);
}

/* ==================== Live Tab Rendering ==================== */

function renderSummary(s) {
  if (!s) return;
  state.summary = s;

  const execBadge = $("execModeBadge");
  if (s.execution_mode === "EXCHANGE_LIVE") {
    execBadge.className = "stamp stamp-neg";
    execBadge.textContent = `LIVE (${(s.live_exchange || "binance").toUpperCase()})`;
  } else if (s.execution_mode === "EXCHANGE_TESTNET") {
    execBadge.className = "stamp stamp-pos";
    execBadge.textContent = `TESTNET (${(s.testnet_exchange || "binance").toUpperCase()})`;
  } else {
    execBadge.className = "stamp stamp-tech";
    execBadge.textContent = "PAPER LOCAL";
  }

  const mktBadge = $("marketTypeBadge");
  if (mktBadge) {
    const isFut = s.market_type === "futures";
    const lev = Number(s.futures_leverage || 1);
    if (isFut) {
      mktBadge.className = s.enable_short_selling ? "stamp stamp-warn" : "stamp stamp-tech";
      mktBadge.textContent = `FUT ${lev}x${s.enable_short_selling ? " · SHORT" : ""}`;
    } else {
      mktBadge.className = "stamp stamp-muted";
      mktBadge.textContent = "SPOT 1x";
    }
  }

  const wsFeed = $("wsFeedBadge");
  if (wsFeed) {
    if (s.ws_feed_connected) {
      wsFeed.className = "stamp stamp-pos";
      wsFeed.innerHTML = `<i class="led"></i>${(s.ws_feed_provider || "WS").toUpperCase()}`;
    } else {
      wsFeed.className = "stamp stamp-muted";
      wsFeed.textContent = "POLLING";
    }
  }

  const userWsBadge = $("userWsBadge");
  if (userWsBadge) {
    const uws = s.user_ws_stream || {};
    if (uws.connected) {
      userWsBadge.className = "stamp stamp-pos";
      userWsBadge.innerHTML = `<i class="led"></i>LIVE`;
    } else if (uws.active ?? uws.should_run) {
      userWsBadge.className = "stamp stamp-tech";
      userWsBadge.textContent = "READY";
    } else {
      userWsBadge.className = "stamp stamp-muted";
      userWsBadge.textContent = "IDLE";
    }
  }

  const gemBadge = $("geminiStatusBadge");
  if (s.gemini_live) {
    gemBadge.className = "stamp stamp-pos";
    gemBadge.textContent = `${s.gemini_model}`;
  } else {
    gemBadge.className = "stamp stamp-warn";
    gemBadge.textContent = "HEURISTIC";
  }

  const alertBadge = $("alertsStatusBadge");
  const activeAlerts = [];
  if (s.telegram_enabled) activeAlerts.push("TG");
  if (s.discord_enabled) activeAlerts.push("DC");
  if (activeAlerts.length) {
    alertBadge.className = "stamp stamp-pos";
    alertBadge.textContent = activeAlerts.join(" + ");
  } else {
    alertBadge.className = "stamp stamp-muted";
    alertBadge.textContent = "OFF";
  }

  const startBtn = $("btnStartPause");
  if (s.bot_running) {
    startBtn.innerHTML = `${ICON.pause}<span>Pause Bot</span>`;
    startBtn.className = "btn btn-secondary";
  } else {
    startBtn.innerHTML = `${ICON.play}<span>Start Bot</span>`;
    startBtn.className = "btn btn-primary";
  }

  const ksBtn = $("btnKillSwitch");
  if (s.kill_switch) {
    ksBtn.innerHTML = `${ICON.shield}<span>Kill-Switch: ON</span>`;
    ksBtn.className = "btn btn-danger";
  } else {
    ksBtn.innerHTML = `${ICON.shield}<span>Kill-Switch: OFF</span>`;
    ksBtn.className = "btn btn-danger-outline";
  }

  const banner = $("safetyBanner");
  if (!s.circuit_breaker_ok || s.kill_switch) {
    banner.classList.remove("hidden");
    $("safetyBannerText").textContent = `RISK PROTECTION ACTIVE // ${s.circuit_breaker_message}`;
  } else {
    banner.classList.add("hidden");
  }

  $("kpiEquity").textContent = fmtUsd(s.equity);
  $("kpiInitial").textContent = `INIT ${fmtUsd(s.initial_capital)}`;
  $("kpiCash").textContent = fmtUsd(s.cash);
  $("kpiPositionsVal").textContent = `EXPOSURE ${fmtUsd(s.positions_value)}`;

  const totalPnlEl = $("kpiTotalPnl");
  totalPnlEl.textContent = `${s.total_pnl >= 0 ? "+" : ""}${fmtUsd(s.total_pnl)}`;
  totalPnlEl.className = `kpi-value mono ${s.total_pnl >= 0 ? "text-pos" : "text-neg"}`;
  const pnlPctEl = $("kpiTotalPnlPct");
  pnlPctEl.textContent = fmtPct(s.total_pnl_pct);
  pnlPctEl.className = `kpi-sub mono ${s.total_pnl_pct >= 0 ? "text-pos" : "text-neg"}`;

  const dailyEl = $("kpiDailyPnl");
  dailyEl.textContent = fmtPct(s.daily_pnl_pct);
  dailyEl.className = `kpi-value mono ${s.daily_pnl_pct >= 0 ? "text-pos" : "text-neg"}`;
  $("kpiDrawdown").textContent = `DD ${Number(s.drawdown_pct || 0).toFixed(2)}%`;

  $("kpiWinRate").textContent = `${Number(s.win_rate_pct || 0).toFixed(1)}%`;
  $("kpiTradesPF").textContent = `${s.total_trades} TRADES · PF ${Number(s.profit_factor || 0).toFixed(2)}`;
  $("lastCycleBadge").textContent = s.last_cycle_at
    ? `LAST SCAN ${fmtShortTime(s.last_cycle_at).toUpperCase()}`
    : "IDLE · NOT SCANNED";

  for (const sc of s.latest_scans || []) {
    if (sc.symbol && sc.price) {
      state.quoteMeta[sc.symbol] = {
        ...(state.quoteMeta[sc.symbol] || {}),
        price: sc.price,
      };
    }
  }

  const wl = s.watchlist || ["BTC/USDT", "ETH/USDT", "SOL/USDT"];
  syncSymbolDropdowns(wl);
  renderSidebarWatchlist(wl, s.latest_scans || []);

  const shellEl = $("terminalShell");
  if (shellEl) {
    shellEl.classList.toggle("bot-live", Boolean(s.bot_running && !s.kill_switch));
  }
  if (state.sentinel) {
    state.sentinel.setWatchlist(wl, s.latest_scans || [], state.quoteMeta);
    const desiredBase =
      s.kill_switch || !s.circuit_breaker_ok
        ? "LOCKDOWN"
        : s.bot_running
        ? "PATROL"
        : "STANDBY";
    state.sentinel.setBaseMode(desiredBase);
    syncSentinelBadge();
  }
  updateSentinelClock();

  $("openPosCount").textContent = `${s.open_positions_count} OPEN`;
  const navPill = $("navPosPill");
  if (navPill) {
    const cnt = Number(s.open_positions_count || 0);
    navPill.textContent = String(cnt);
    navPill.classList.toggle("hidden", cnt <= 0);
  }
  const posBody = $("positionsBody");
  if (!s.positions || s.positions.length === 0) {
    posBody.innerHTML = `<tr><td colspan="8" class="empty-cell">Belum ada posisi terbuka. Klik <strong>Run Cycle</strong> untuk memindai pasar.</td></tr>`;
  } else {
    posBody.innerHTML = s.positions
      .map((p) => {
        const cls = p.unrealized_pnl >= 0 ? "text-pos" : "text-neg";
        const pSide = String(p.side || "LONG").toUpperCase();
        const pLev = Number(p.leverage || 1);
        const sideBadge =
          pSide === "SHORT"
            ? `<span class="stamp stamp-neg" title="${p.liquidation_price > 0 ? `Liq: ${fmtPrice(p.liquidation_price)}` : ""}">SHORT${pLev > 1 ? ` ${pLev}x` : ""}</span>`
            : `<span class="stamp stamp-pos">LONG${pLev > 1 ? ` ${pLev}x` : ""}</span>`;
        const brokerBadge =
          p.broker_mode === "EXCHANGE_LIVE"
            ? `<span class="stamp stamp-neg" title="Order ID: ${escapeHtml(p.exchange_order_id || "")}">LIVE</span>`
            : p.broker_mode === "EXCHANGE_TESTNET"
            ? `<span class="stamp stamp-pos" title="Order ID: ${escapeHtml(p.exchange_order_id || "")}">TESTNET</span>`
            : `<span class="stamp stamp-muted">PAPER</span>`;
        const tp1Display = p.tp1_hit
          ? `<span class="stamp stamp-pos">TP1 BE</span>`
          : p.tp1_price > 0
          ? `<span class="text-muted">${fmtPrice(p.tp1_price)}</span>`
          : `--`;
        const slPx = Number(p.stop_loss || 0);
        const tpPx = Number(p.take_profit || 0);
        const mkPx = Number(p.mark_price || p.entry_price || 0);
        let proxPct = 50;
        if (slPx > 0 && tpPx > 0 && Math.abs(tpPx - slPx) > 1e-12) {
          const raw = pSide === "SHORT" ? ((slPx - mkPx) / (slPx - tpPx)) * 100 : ((mkPx - slPx) / (tpPx - slPx)) * 100;
          proxPct = Math.max(0, Math.min(100, raw));
        }
        const proxColor = proxPct >= 60 ? "var(--pos)" : proxPct <= 30 ? "var(--neg)" : "var(--accent)";
        const stratBadge = p.strategy_id
          ? `<span class="stamp stamp-tech" style="margin-left:4px;">${escapeHtml(p.strategy_id)}</span>`
          : "";
        const qCur = p.quote_currency || inferQuoteCurrency(p.symbol);
        const tp1Fmt = p.tp1_price && Number(p.tp1_price) > 0
          ? `<span class="${p.tp1_hit ? "text-pos" : "text-muted"}">${fmtPrice(p.tp1_price, qCur)}${p.tp1_hit ? "✓" : ""}</span>`
          : `--`;
        return `
          <tr data-pos-sym="${escapeHtml(p.symbol)}" data-side="${pSide}" data-entry="${Number(p.entry_price)}" data-qty="${Number(p.qty)}" data-sl="${slPx}" data-tp="${tpPx}" data-lev="${pLev}" data-qcur="${escapeHtml(qCur)}" data-broker="${escapeHtml(p.broker_mode || "")}">
            <td><strong class="mono">${escapeHtml(p.symbol)}</strong> ${sideBadge}${stratBadge}</td>
            <td>${brokerBadge}</td>
            <td class="mono num">${Number(p.qty).toFixed(6)}</td>
            <td class="mono num">${fmtPrice(p.entry_price, qCur)}</td>
            <td class="mono num pos-mark-cell">${fmtPrice(p.mark_price, qCur)}</td>
            <td class="mono small">
              <div><span class="text-neg">${fmtPrice(p.stop_loss, qCur)}</span> / ${tp1Fmt} / <span class="text-pos">${fmtPrice(p.take_profit, qCur)}</span></div>
              <div class="pos-prox-track" title="Jarak SL → TP2 (${proxPct.toFixed(0)}%)">
                <div class="pos-prox-fill" style="width:${proxPct.toFixed(1)}%;background:${proxColor};"></div>
              </div>
            </td>
            <td class="mono num pos-upnl-cell ${cls}">${p.unrealized_pnl >= 0 ? "+" : ""}${fmtUsd(p.unrealized_pnl)} (${fmtPct(p.unrealized_pnl_pct)})</td>
            <td class="col-sticky-action">
              <div class="pos-actions-row">
                <button type="button" class="btn btn-secondary btn-xs btn-be-pos" data-be-sym="${escapeHtml(p.symbol)}" title="Kunci SL ke Break-Even (+ fee)">BE</button>
                <button type="button" class="btn btn-secondary btn-xs btn-edit-pos" data-edit-sym="${escapeHtml(p.symbol)}" title="Ubah SL / TP posisi ini">Edit</button>
                <button type="button" class="btn btn-secondary btn-xs btn-close-pos" data-close-sym="${escapeHtml(p.symbol)}" data-close-ratio="0.5" title="Tutup sebagian 50% posisi">50%</button>
                <button type="button" class="btn btn-danger-outline btn-xs btn-close-pos" data-close-sym="${escapeHtml(p.symbol)}" data-close-ratio="1">Close</button>
              </div>
            </td>
          </tr>
        `;
      })
      .join("");
  }
  renderOpenOrders(s.open_orders || []);
  renderPriceAlerts(s.price_alerts || []);
  syncPositionPriceLines();
  if (s.quant_telemetry) {
    renderQuantTelemetry(s.quant_telemetry);
  }
  renderLiveOpsBar(s);
}

function renderOpenOrders(orders) {
  const body = $("openOrdersBody");
  const badge = $("openOrdersCount");
  const list = Array.isArray(orders) ? orders : [];
  if (badge) {
    badge.textContent = `${list.length} OPEN`;
    badge.className = `stamp ${list.length > 0 ? "stamp-tech" : "stamp-muted"}`;
  }
  if (!body) return;
  if (!list.length) {
    body.innerHTML = `<tr><td colspan="7" class="empty-cell">Tidak ada Limit GTC order menggantung saat ini.</td></tr>`;
    return;
  }
  body.innerHTML = list
    .map((o) => {
      const side = String(o.side || "LONG").toUpperCase();
      const lev = Number(o.leverage || 1);
      const sideCls = side === "SHORT" ? "stamp-neg" : "stamp-pos";
      const qCur = inferQuoteCurrency(o.symbol);
      const bCls = o.broker_mode === "EXCHANGE_LIVE" ? "stamp-neg" : o.broker_mode === "EXCHANGE_TESTNET" ? "stamp-pos" : "stamp-muted";
      return `
        <tr>
          <td><strong class="mono">${escapeHtml(o.symbol)}</strong> <span class="stamp ${sideCls}">${side}${lev > 1 ? ` ${lev}x` : ""}</span></td>
          <td><span class="stamp ${bCls}">${escapeHtml(o.broker_mode || "PAPER")}</span></td>
          <td class="mono num">${Number(o.qty || 0).toFixed(6)}</td>
          <td class="mono num"><strong>${fmtPrice(o.limit_price, qCur)}</strong></td>
          <td class="mono num">${fmtUsd(o.margin_reserved)}</td>
          <td class="mono small"><span class="text-neg">${fmtPrice(o.stop_loss, qCur)}</span> / <span class="text-pos">${fmtPrice(o.take_profit, qCur)}</span></td>
          <td class="col-sticky-action">
            <button type="button" class="btn btn-danger-outline btn-xs btn-cancel-open-order" data-cancel-oid="${escapeHtml(o.client_order_id)}">Cancel</button>
          </td>
        </tr>
      `;
    })
    .join("");
}

function renderPriceAlerts(alerts) {
  const listEl = $("priceAlertsList");
  const badge = $("activeAlertsBadge");
  const list = Array.isArray(alerts) ? alerts : [];
  const activeCount = list.filter((a) => !a.triggered).length;
  if (badge) {
    badge.textContent = `${activeCount} AKTIF`;
    badge.className = `stamp ${activeCount > 0 ? "stamp-accent" : "stamp-muted"}`;
  }
  if (!listEl) return;
  if (!list.length) {
    listEl.innerHTML = `<span class="text-muted">Belum ada price alert aktif. Harga alert juga tampil sebagai garis putus-putus kuning di grafik.</span>`;
    return;
  }
  listEl.innerHTML = list
    .slice(0, 12)
    .map((a) => {
      const trig = Boolean(a.triggered);
      const qCur = inferQuoteCurrency(a.symbol);
      const op = a.condition === "BELOW" ? "≤" : "≥";
      const noteTxt = a.note ? ` · ${escapeHtml(a.note)}` : "";
      const trigTag = trig ? `<span class="stamp stamp-accent">TERPICU</span>` : `<span class="stamp stamp-tech">AKTIF</span>`;
      return `
        <span class="alert-chip ${trig ? "is-triggered" : ""}">
          ${trigTag}
          <strong>${escapeHtml(a.symbol)}</strong>
          <span>${op} ${fmtPrice(a.target_price, qCur)}${noteTxt}</span>
          <button type="button" class="alert-chip-del" data-del-alert="${a.id}" title="Hapus Alert">&times;</button>
        </span>
      `;
    })
    .join("");
}

function renderLiveAiCooldownStrip() {
  const wrap = $("liveAiCooldownStrip");
  if (!wrap) return;
  const provs = (state.aiProvidersSnap?.providers || []).filter((p) => p.configured);
  if (!provs.length) {
    wrap.innerHTML = `<span class="stamp stamp-muted">HEURISTIC ONLY</span>`;
    return;
  }
  const elapsedSec = state.aiProvidersFetchedAt ? Math.max(0, Math.floor((Date.now() - state.aiProvidersFetchedAt) / 1000)) : 0;
  wrap.innerHTML = provs
    .map((p) => {
      const rem = Math.max(0, Math.round(Number(p.cooldown_remaining_sec || 0) - elapsedSec));
      const nm = String(p.provider || "").toUpperCase();
      if (rem > 0) {
        const mins = Math.floor(rem / 60);
        const secs = rem % 60;
        const tStr = mins > 0 ? `${mins}m${String(secs).padStart(2, "0")}s` : `${secs}s`;
        return `<span class="stamp stamp-warn" title="${escapeHtml(p.last_error || "Rate-limit cooldown")}">${escapeHtml(nm)}: CD ${tStr}</span>`;
      }
      return `<span class="stamp stamp-pos" title="Model: ${escapeHtml(p.model || "")} · OK ${p.success_count || 0}">${escapeHtml(nm)}: READY</span>`;
    })
    .join("");
}

function renderLiveOpsBar(s) {
  if (!s) return;
  const exCard = $("exchangeBalanceCard");
  const exAcc = s.exchange_account;
  if (exCard) {
    if (exAcc && exAcc.active) {
      exCard.classList.remove("hidden");
      const modeLbl = exAcc.mode === "EXCHANGE_LIVE" ? "LIVE" : "TESTNET";
      if ($("exBalModeBadge")) {
        $("exBalModeBadge").className = exAcc.connected
          ? exAcc.mode === "EXCHANGE_LIVE"
            ? "stamp stamp-neg"
            : "stamp stamp-pos"
          : "stamp stamp-warn";
        $("exBalModeBadge").textContent = `${modeLbl} ${(exAcc.exchange || "").toUpperCase()}`;
      }
      if ($("exBalText")) {
        if (exAcc.connected) {
          const extras = Object.entries(exAcc.balances || {})
            .filter(([k, v]) => k !== "USDT" && Number(v?.total || 0) > 0)
            .slice(0, 3)
            .map(([k, v]) => `${k} ${Number(v.total).toFixed(4)}`)
            .join(" · ");
          $("exBalText").textContent = `USDT Free ${fmtUsd(exAcc.usdt_free)} / Total ${fmtUsd(exAcc.usdt_total)}${extras ? ` · ${extras}` : ""}`;
        } else {
          $("exBalText").textContent = `Saldo Bursa belum terhubung (${exAcc.error || "cek API key"})`;
        }
      }
    } else {
      exCard.classList.add("hidden");
    }
  }

  if (s.ai_providers) {
    state.aiProvidersSnap = s.ai_providers;
    state.aiProvidersFetchedAt = Date.now();
  }
  renderLiveAiCooldownStrip();

  const mc = s.quant_telemetry?.macro_calendar;
  const macroPill = $("liveMacroPill");
  const macroNext = $("liveMacroNext");
  if (mc && macroPill) {
    if (!mc.enabled) {
      macroPill.className = "stamp stamp-muted";
      macroPill.textContent = "MACRO: OFF";
    } else if (!mc.allowed) {
      macroPill.className = "stamp stamp-neg";
      macroPill.textContent = `BLACKOUT: ${mc.active_event?.name || "MACRO"}`;
    } else if (mc.sl_tighten_factor < 1.0) {
      macroPill.className = "stamp stamp-warn";
      macroPill.textContent = `MACRO SOON · SL×${mc.sl_tighten_factor}`;
    } else {
      macroPill.className = "stamp stamp-pos";
      macroPill.textContent = "MACRO: AMAN";
    }
    macroPill.title = mc.reason || "";
    if (macroNext) {
      const nextEv = (mc.upcoming_events || [])[0];
      if (nextEv) {
        const hrs = Number(nextEv.minutes_until || 0) / 60.0;
        const when = Math.abs(hrs) >= 24 ? `${(hrs / 24).toFixed(1)}h` : `${hrs.toFixed(1)}j`;
        macroNext.textContent = `Next: ${nextEv.name} (${when})`;
      } else {
        macroNext.textContent = "--";
      }
    }
  }
}

function syncSymbolDropdowns(watchlist) {
  for (const id of ["chartSymbol", "btSymbol", "trSymbol", "optSymbol"]) {
    const sel = $(id);
    if (!sel) continue;
    const existing = Array.from(sel.options).map((o) => o.value);
    if (existing.join(",") !== watchlist.join(",")) {
      const current = sel.value;
      sel.innerHTML = watchlist.map((s) => `<option value="${escapeHtml(s)}">${escapeHtml(s)}</option>`).join("");
      if (watchlist.includes(current)) sel.value = current;
    }
  }
}

function renderTrades(trades) {
  $("tradesCountBadge").textContent = `${trades.length} TRADES`;
  const body = $("tradesBody");
  if (!trades.length) {
    body.innerHTML = `<tr><td colspan="7" class="empty-cell">Belum ada transaksi selesai.</td></tr>`;
    return;
  }
  body.innerHTML = trades
    .slice(0, 30)
    .map((t) => {
      const cls = t.realized_pnl >= 0 ? "text-pos" : "text-neg";
      const tSide = String(t.side || "LONG").toUpperCase();
      const sideStamp = `<span class="stamp ${tSide === "SHORT" ? "stamp-neg" : "stamp-pos"}">${tSide}</span>`;
      const broker =
        t.broker_mode === "EXCHANGE_LIVE"
          ? "LIVE"
          : t.broker_mode === "EXCHANGE_TESTNET"
          ? "TESTNET"
          : "PAPER";
      const brokerCls = broker === "LIVE" ? "stamp-neg" : broker === "TESTNET" ? "stamp-pos" : "stamp-muted";
      const stratTag = t.strategy_id
        ? `<span class="stamp stamp-tech" style="margin-left:4px;">${escapeHtml(t.strategy_id)}</span>`
        : "";
      return `
        <tr>
          <td class="mono small">${fmtShortTime(t.closed_at)}</td>
          <td><strong class="mono">${escapeHtml(t.symbol)}</strong> ${sideStamp}${stratTag}</td>
          <td><span class="stamp ${brokerCls}">${broker}</span></td>
          <td class="mono">${fmtPrice(t.entry_price)} → ${fmtPrice(t.exit_price)}</td>
          <td class="mono num text-muted">${fmtUsd(t.fee)}</td>
          <td class="mono num ${cls}">${t.realized_pnl >= 0 ? "+" : ""}${fmtUsd(t.realized_pnl)} (${fmtPct(t.realized_pnl_pct)})</td>
          <td><span class="stamp stamp-muted">${escapeHtml(t.reason)}</span></td>
        </tr>
      `;
    })
    .join("");
}

function renderAiLogs(logs) {
  const feed = $("aiFeed");
  if (!logs.length) {
    feed.innerHTML = `<div class="empty-box">Belum ada log AI. Klik <strong>Run Cycle</strong> atau <strong>Validate AI</strong>.</div>`;
    return;
  }
  feed.innerHTML = logs
    .map((log) => {
      const decCls =
        log.decision === "APPROVE"
          ? "stamp-pos"
          : log.decision === "REDUCE_SIZE"
          ? "stamp-warn"
          : "stamp-neg";
      const itemDecCls =
        log.decision === "APPROVE"
          ? "dec-approve"
          : log.decision === "REDUCE_SIZE"
          ? "dec-reduce"
          : "dec-veto";
      const mlCls =
        log.ml_signal === "BUY" ? "text-pos" : log.ml_signal === "SELL" ? "text-neg" : "text-muted";
      const catalysts = (log.key_catalysts || [])
        .slice(0, 3)
        .map((c) => `<li>${escapeHtml(c)}</li>`)
        .join("");

      const sent = Math.max(-1, Math.min(1, Number(log.sentiment_score || 0)));
      const sentWidth = Math.abs(sent) * 50;
      const sentLeft = sent >= 0 ? 50 : 50 - sentWidth;
      const sentColor = sent >= 0.15 ? PALETTE.pos : sent <= -0.15 ? PALETTE.neg : PALETTE.accent;

      return `
        <article class="ai-item ${itemDecCls}">
          <div class="ai-item-head">
            <div class="ai-item-sym">
              <strong class="mono">${escapeHtml(log.symbol)}</strong>
              <span class="mono small text-muted">${fmtPrice(log.price)}</span>
            </div>
            <div class="ai-item-stamps">
              <span class="stamp ${decCls}">${escapeHtml(log.decision)}</span>
              <span class="stamp stamp-muted">${escapeHtml(log.executed_action)}</span>
            </div>
          </div>
          <div class="ai-item-meta mono">
            <span class="${mlCls}">${escapeHtml(log.ml_signal)} ${(log.ml_prob_up * 100).toFixed(1)}%</span>
            <span class="ai-meta-sep">/</span>
            <span>${escapeHtml(log.market_regime)}</span>
            <span class="ai-meta-sep">/</span>
            <span>${escapeHtml(log.model_used)}</span>
          </div>
          <div class="sent-bar-wrap">
            <span class="small mono text-muted" style="min-width:70px;">SENT ${sent >= 0 ? "+" : ""}${sent.toFixed(2)}</span>
            <div class="sent-track">
              <div class="sent-mid"></div>
              <div class="sent-fill" style="left:${sentLeft.toFixed(1)}%; width:${sentWidth.toFixed(1)}%; background:${sentColor};"></div>
            </div>
          </div>
          <p class="ai-reason">${escapeHtml(log.reasoning)}</p>
          ${catalysts ? `<ul class="ai-catalysts">${catalysts}</ul>` : ""}
          <div class="ai-item-foot mono">${fmtShortTime(log.timestamp).toUpperCase()} // ${escapeHtml(log.source)}</div>
        </article>
      `;
    })
    .join("");
}

function renderNews(items) {
  const el = $("newsFeed");
  if (!items || !items.length) {
    el.innerHTML = `<div class="empty-box">Belum ada berita RSS tersedia saat ini.</div>`;
    return;
  }
  el.innerHTML = items
    .map(
      (n) => `
      <a class="news-item" href="${escapeHtml(safeHref(n.link))}" target="_blank" rel="noopener noreferrer">
        <div class="news-title">${escapeHtml(n.title)}</div>
        <div class="news-meta mono">${escapeHtml(n.source)}${n.published ? ` // ${escapeHtml(n.published.slice(0, 22))}` : ""}</div>
      </a>
    `
    )
    .join("");
}

function renderPaperEquity(snapshots) {
  if (!state.charts.paperEqSeries || !snapshots.length) return;
  const pts = dedupeTimeSeries(
    snapshots.map((s) => ({
      time: Math.floor(new Date(s.timestamp).getTime() / 1000),
      value: Number(s.equity),
    }))
  );
  if (pts.length) {
    state.charts.paperEqSeries.setData(pts);
    state.charts.paperEq.timeScale().fitContent();
  }
}

/* ==================== Analytics Tab Rendering ==================== */

function renderAnalytics(data) {
  const veto = data.veto_scorecard || {};
  const ta = data.trade_analytics || {};

  const valAdd = Number(veto.ai_value_add_pct || 0);
  const badge = $("vetoValueAddBadge");
  badge.textContent = `AI VALUE-ADD: ${fmtPct(valAdd)}`;
  badge.className = `stamp ${valAdd > 0 ? "stamp-pos" : valAdd < 0 ? "stamp-neg" : "stamp-tech"}`;

  $("scTotalVetoes").textContent = `${veto.total_buy_candidates || 0} / ${veto.total_vetoes || 0}`;
  $("scEvalVetoes").textContent = `${veto.evaluated_vetoes || 0} VETO EVALUATED`;
  $("scVetoAcc").textContent = `${Number(veto.veto_accuracy_pct || 0).toFixed(1)}%`;
  $("scAvoidedLoss").textContent = `AVOIDED LOSS: ${Number(veto.estimated_avoided_loss_pct || 0).toFixed(2)}%`;

  const avgVetoEl = $("scAvgVetoRet");
  avgVetoEl.textContent = fmtPct(veto.avg_return_after_veto_pct || 0);
  avgVetoEl.className = `kpi-value mono ${(veto.avg_return_after_veto_pct || 0) <= 0 ? "text-pos" : "text-neg"}`;

  $("scAppWinRate").textContent = `${Number(veto.approved_win_rate_pct || 0).toFixed(1)}%`;
  $("scAvgAppRet").textContent = `AVG RET: ${fmtPct(veto.avg_return_after_approve_pct || 0)}`;

  const vaEl = $("scValueAdd");
  vaEl.textContent = fmtPct(valAdd);
  vaEl.className = `kpi-value mono ${valAdd >= 0 ? "text-pos" : "text-neg"}`;

  const vetoBody = $("vetoEvalBody");
  const evals = veto.recent_evaluations || [];
  if (!evals.length) {
    vetoBody.innerHTML = `<tr><td colspan="8" class="empty-cell">Belum ada sinyal BUY yang melewati horizon evaluasi.</td></tr>`;
  } else {
    vetoBody.innerHTML = evals
      .map((ev) => {
        const retCls = ev.forward_return_pct >= 0 ? "text-pos" : "text-neg";
        const outCls =
          ev.outcome === "SAVED" || ev.outcome === "GOOD_ENTRY" ? "stamp-pos" : "stamp-neg";
        return `
          <tr>
            <td class="mono small">${fmtShortTime(ev.timestamp)}</td>
            <td><strong class="mono">${escapeHtml(ev.symbol)}</strong></td>
            <td><span class="stamp ${ev.decision === "VETO" ? "stamp-neg" : "stamp-pos"}">${escapeHtml(ev.decision)}</span></td>
            <td class="mono small text-muted">${escapeHtml(ev.source)}</td>
            <td class="mono num">${fmtPrice(ev.price_at_signal)}</td>
            <td class="mono num">${fmtPrice(ev.price_after_horizon)}</td>
            <td class="mono num ${retCls}">${fmtPct(ev.forward_return_pct)}</td>
            <td><span class="stamp ${outCls}">${escapeHtml(ev.outcome)}</span></td>
          </tr>
        `;
      })
      .join("");
  }

  renderExecutionQualityScorecard(ta.execution_quality);
  renderBreakdownTable($("anaRegimeBody"), ta.by_regime || []);
  if ($("anaStrategyBody")) renderBreakdownTable($("anaStrategyBody"), ta.by_strategy || []);
  renderBreakdownTable($("anaReasonBody"), ta.by_reason || []);
  renderBreakdownTable($("anaSymbolBody"), ta.by_symbol || []);
  renderMonteCarloGrid($("liveMonteCarloGrid"), ta.live_monte_carlo);
}

function renderExecutionQualityScorecard(eq) {
  if (!eq) return;
  if ($("eqMakerRate")) $("eqMakerRate").textContent = `${Number(eq.maker_fill_rate_pct || 0).toFixed(1)}%`;
  if ($("eqMakerSub")) $("eqMakerSub").textContent = `${eq.maker_count || 0}/${eq.total_trades || 0} MAKER FILLS`;
  if ($("eqSlipBps")) {
    const bps = Number(eq.avg_slippage_bps || 0);
    $("eqSlipBps").textContent = `${bps >= 0 ? "+" : ""}${bps.toFixed(2)} bps`;
    $("eqSlipBps").className = `kpi-value mono ${bps <= 5 ? "text-pos" : "text-neg"}`;
  }
  if ($("eqSlipUsd")) $("eqSlipUsd").textContent = `TOTAL ${fmtUsd(eq.total_slippage_usd || 0)}`;
  if ($("eqFeesUsd")) $("eqFeesUsd").textContent = fmtUsd(eq.total_fees_usd || 0);
  if ($("eqSpreadSub")) $("eqSpreadSub").textContent = `AVG SPREAD ${Number(eq.avg_spread_pct || 0).toFixed(3)}%`;
  const topMode = (eq.by_broker_mode || [])[0]?.broker_mode || "PAPER_LOCAL";
  if ($("eqTopMode")) $("eqTopMode").textContent = topMode.replace("EXCHANGE_", "");

  const body = $("eqOrderTypeBody");
  if (!body) return;
  const rows = [
    ...(eq.by_order_type || []).map((r) => ({ ...r, label: `ORDER · ${r.order_type}` })),
    ...(eq.by_broker_mode || []).map((r) => ({ ...r, label: `BROKER · ${r.broker_mode}` })),
  ];
  if (!rows.length) {
    body.innerHTML = `<tr><td colspan="6" class="empty-cell">Belum ada data kualitas eksekusi.</td></tr>`;
    return;
  }
  body.innerHTML = rows
    .map((r) => {
      const cls = Number(r.total_pnl || 0) >= 0 ? "text-pos" : "text-neg";
      return `
        <tr>
          <td><strong class="mono">${escapeHtml(r.label)}</strong></td>
          <td class="mono num">${r.trades}</td>
          <td class="mono num">${Number(r.maker_fill_rate_pct || 0).toFixed(1)}%</td>
          <td class="mono num">${Number(r.avg_slippage_bps || 0).toFixed(2)} bps</td>
          <td class="mono num">${fmtUsd(r.total_fees_usd || 0)}</td>
          <td class="mono num ${cls}">${Number(r.total_pnl || 0) >= 0 ? "+" : ""}${fmtUsd(r.total_pnl || 0)}</td>
        </tr>
      `;
    })
    .join("");
}

/* ==================== Drift & Models Rendering ==================== */

function renderDriftOverview(drift) {
  if (!drift) return;
  const policyBadge = $("driftPolicyBadge");
  policyBadge.textContent = drift.auto_retrain_enabled
    ? `AUTO-RETRAIN: ON (${drift.retrain_interval_days}D / -${Math.round(drift.drift_accuracy_drop_pct * 100)}%)`
    : "AUTO-RETRAIN: OFF";
  policyBadge.className = drift.auto_retrain_enabled ? "stamp stamp-pos" : "stamp stamp-muted";

  const grid = $("driftGrid");
  const syms = drift.symbols || [];
  if (!syms.length) {
    grid.innerHTML = `<div class="empty-box">Watchlist kosong.</div>`;
  } else {
    grid.innerHTML = syms
      .map((d) => {
        const stCls =
          d.status === "HEALTHY"
            ? "stamp-pos"
            : d.status === "DRIFT_DETECTED"
            ? "stamp-neg"
            : "stamp-warn";
        const liveAccStr = d.live_accuracy != null ? `${(d.live_accuracy * 100).toFixed(1)}%` : "WAITING HORIZON";
        return `
          <div class="drift-card">
            <div class="ai-item-head">
              <strong class="mono">${escapeHtml(d.symbol)} (${escapeHtml(d.timeframe)})</strong>
              <span class="stamp ${stCls}"><i class="led"></i>${escapeHtml(d.status)}</span>
            </div>
            <div class="ai-item-meta mono">
              <span>OOS AUC ${Number(d.baseline_oos_auc || 0).toFixed(3)}</span>
              <span class="ai-meta-sep">/</span>
              <span>AGE ${Number(d.model_age_days || 0).toFixed(1)}D</span>
            </div>
            <div class="ai-item-meta mono">
              <span>LIVE ACC ${liveAccStr} (${d.evaluated_predictions} EVAL)</span>
            </div>
            <div class="small text-muted">${escapeHtml(d.message)}</div>
          </div>
        `;
      })
      .join("");
  }

  const histBody = $("modelHistoryBody");
  const hist = drift.history || [];
  if (!hist.length) {
    histBody.innerHTML = `<tr><td colspan="8" class="empty-cell">Belum ada riwayat training.</td></tr>`;
  } else {
    histBody.innerHTML = hist
      .map(
        (h) => `
        <tr>
          <td class="mono small">${fmtShortTime(h.timestamp)}</td>
          <td><strong class="mono">${escapeHtml(h.symbol)}</strong> <span class="mono small text-muted">${escapeHtml(h.timeframe)}</span></td>
          <td><span class="stamp ${h.trigger_reason === "DRIFT" ? "stamp-neg" : "stamp-muted"}">${escapeHtml(h.trigger_reason)}</span></td>
          <td class="mono num">${Number(h.oos_roc_auc).toFixed(3)}</td>
          <td class="mono num text-muted">${Number(h.lgbm_auc).toFixed(3)}</td>
          <td class="mono num text-muted">${Number(h.xgb_auc).toFixed(3)}</td>
          <td class="mono num">${(Number(h.oos_accuracy) * 100).toFixed(1)}%</td>
          <td class="mono num text-muted">${h.samples}</td>
        </tr>
      `
      )
      .join("");
  }
}

function renderModels(models) {
  const grid = $("modelsGrid");
  if (!models || !models.length) {
    grid.innerHTML = `<div class="empty-box" style="background:var(--bg-pane);">Belum ada model tersimpan. Klik <strong>Train Ensemble Model</strong> atau jalankan Backtest.</div>`;
    return;
  }
  grid.innerHTML = models
    .map((m) => {
      const met = m.metrics || {};
      const maxImp = Math.max(...(m.top_features || []).map((f) => f.importance), 0.01);
      const featRows = (m.top_features || [])
        .slice(0, 9)
        .map(
          (f) => `
          <div class="feat-bar-row">
            <span class="mono">${escapeHtml(f.feature)}</span>
            <div class="feat-track"><div class="feat-fill" style="width:${(f.importance / maxImp) * 100}%"></div></div>
            <span class="mono num text-muted">${(f.importance * 100).toFixed(1)}%</span>
          </div>
        `
        )
        .join("");

      const lgbAuc = met.lgbm_oos_roc_auc != null ? Number(met.lgbm_oos_roc_auc).toFixed(3) : "--";
      const xgbAuc = met.xgb_oos_roc_auc != null ? Number(met.xgb_oos_roc_auc).toFixed(3) : "--";
      const brierStr = met.oos_brier_score != null ? Number(met.oos_brier_score).toFixed(4) : "--";
      const featCount = met.feature_count != null ? `${met.feature_count}F` : "36F";
      const labelTag = met.labeling_mode === "triple_barrier" ? "TRIPLE-BARRIER" : "FWD-RET";
      const calibStamp = met.calibrated ? `<span class="stamp stamp-pos">PLATT CALIB</span>` : "";

      return `
        <section class="pane-block">
          <div class="pane-head">
            <h2 class="pane-title mono">${escapeHtml(met.symbol || m.file)} (${escapeHtml(met.timeframe || "")})</h2>
            <div class="head-inline">
              ${calibStamp}
              <span class="stamp stamp-tech">ENS AUC ${Number(met.oos_roc_auc || 0).toFixed(3)}</span>
            </div>
          </div>
          <div class="pane-body">
            <div class="ai-item-meta mono" style="margin-bottom:10px;">
              <span>LGBM ${lgbAuc}</span>
              <span class="ai-meta-sep">/</span>
              <span>XGB ${xgbAuc}</span>
              <span class="ai-meta-sep">/</span>
              <span>ACC ${((met.oos_accuracy || 0) * 100).toFixed(1)}%</span>
              <span class="ai-meta-sep">/</span>
              <span>BRIER ${brierStr}</span>
              <span class="ai-meta-sep">/</span>
              <span>${featCount} · ${labelTag}</span>
            </div>
            <div class="kpi-label mono" style="margin-bottom:8px;">TOP FEATURE IMPORTANCE (TECHNICAL + MTF ALPHA + DERIVATIVES)</div>
            ${featRows}
          </div>
        </section>
      `;
    })
    .join("");
}

function markSettingsDirty(dirty) {
  const pill = $("settingsDirtyPill");
  if (!pill) return;
  pill.className = dirty ? "stamp stamp-warn" : "stamp stamp-muted";
  pill.textContent = dirty ? "UNSAVED CHANGES" : "SYNCED";
}

function syncSettingsToggleDependencies() {
  const isFut = $("setMarketType")?.value === "futures";
  if ($("setFuturesLev")) {
    $("setFuturesLev").disabled = !isFut;
    if (!isFut) $("setFuturesLev").value = "1";
  }
  if ($("setEnableShort")) {
    $("setEnableShort").disabled = !isFut;
    if (!isFut) $("setEnableShort").checked = false;
  }
  const tpOn = Boolean($("setEnablePartialTp")?.checked);
  if ($("setBeOnTp1")) $("setBeOnTp1").disabled = !tpOn;
  if ($("setPartialTpRatio")) $("setPartialTpRatio").disabled = !tpOn;
  if ($("setAtrTp1")) $("setAtrTp1").disabled = !tpOn;
}

function renderAiChainStamps(aiStatus, cfg = null) {
  const wrap = $("aiProviderChainStamps");
  if (!wrap) return;
  const provs = aiStatus?.providers || [];
  if (!provs.length) {
    wrap.innerHTML = `<span class="stamp stamp-muted">HEURISTIC ONLY</span>`;
    return;
  }
  wrap.innerHTML = provs
    .map((p, idx) => {
      const name = String(p.provider || "").toUpperCase();
      if (!p.configured) {
        return `<span class="stamp stamp-muted" title="Belum diisi API key">#${idx + 1} ${escapeHtml(name)}: OFF</span>`;
      }
      if (p.demoted || p.status === "DEMOTED") {
        return `<span class="stamp stamp-warn" title="Auto-demoted ke akhir: ${escapeHtml(p.demote_reason || p.last_error || "Model 404/Billing")}">#${idx + 1} ${escapeHtml(name)}: DEMOTED</span>`;
      }
      if (p.status === "COOLDOWN") {
        return `<span class="stamp stamp-warn" title="${escapeHtml(p.last_error || "Cooldown kuota")}"><i class="led"></i>#${idx + 1} ${escapeHtml(name)}: ${p.cooldown_remaining_sec}s</span>`;
      }
      const keyNote = p.key_count > 1 ? `×${p.key_count}` : "";
      return `<span class="stamp stamp-pos" title="${escapeHtml(p.model || "")} (OK:${p.success_count || 0})"><i class="led"></i>#${idx + 1} ${escapeHtml(name)}${keyNote}: READY</span>`;
    })
    .join("");

  if (cfg) {
    const activeCount = provs.filter((p) => p.configured).length;
    const badge = $("settingsKeyStatus");
    if (badge) {
      badge.className = activeCount > 0 ? "stamp stamp-pos" : "stamp stamp-warn";
      badge.textContent =
        activeCount > 1
          ? `${activeCount} PROVIDERS ACTIVE`
          : activeCount === 1
          ? `1 PROVIDER LIVE`
          : "FALLBACK MODE";
    }
  }
}

function populateSettingsForm(cfg) {
  state.settings = cfg;

  const badge = $("settingsKeyStatus");
  const anyAi = Boolean(cfg.any_ai_configured ?? cfg.gemini_configured);
  badge.className = anyAi ? "stamp stamp-pos" : "stamp stamp-warn";
  badge.textContent = anyAi ? `LIVE (${cfg.gemini_key_masked || "MULTI-AI"})` : "FALLBACK MODE";
  renderAiChainStamps(cfg.ai_providers_status, cfg);

  const tnBadge = $("testnetKeyStatus");
  const exchLabel = (cfg.testnet_exchange || "binance").toUpperCase();
  const liveExchLabel = (cfg.live_exchange || "binance").toUpperCase();
  if (cfg.execution_mode === "EXCHANGE_LIVE") {
    tnBadge.className = "stamp stamp-neg";
    tnBadge.textContent = `${liveExchLabel} LIVE`;
  } else if (cfg.execution_mode === "EXCHANGE_TESTNET") {
    tnBadge.className = "stamp stamp-pos";
    tnBadge.textContent = `${exchLabel} TESTNET`;
  } else {
    tnBadge.className = "stamp stamp-muted";
    tnBadge.textContent = cfg.testnet_configured ? `KEYS READY (${cfg.testnet_key_masked})` : "LOCAL PAPER";
  }

  const nBadge = $("notifStatusBadge");
  const channels = [];
  if (cfg.telegram_configured) channels.push("TG");
  if (cfg.discord_configured) channels.push("DC");
  nBadge.className = channels.length ? "stamp stamp-pos" : "stamp stamp-muted";
  nBadge.textContent = channels.length ? `ACTIVE: ${channels.join(" + ")}` : "OFF";

  $("setApiKey").value = "";
  $("setApiKey").placeholder = cfg.gemini_configured
    ? `Tersimpan (${cfg.gemini_key_masked}) · isi untuk ubah`
    : "Kosongkan jika tetap (bisa key1,key2)";
  $("setGeminiModel").value = cfg.gemini_model || "gemini-4-hydrogen";
  $("setGoogleSearch").checked = Boolean(cfg.enable_google_search);
  $("setCooldown").value = cfg.validation_cooldown_sec;
  if ($("setAiStrategy")) $("setAiStrategy").value = cfg.ai_routing_strategy || "failover";
  if ($("setAiProviderOrder")) {
    const ord = Array.isArray(cfg.ai_provider_order)
      ? cfg.ai_provider_order.join(",")
      : cfg.ai_provider_order || "gemini,groq,openrouter,deepseek,anthropic,openai";
    $("setAiProviderOrder").value = ord;
  }

  const setMaskedPlaceholder = (id, configured, masked, fallback) => {
    const el = $(id);
    if (!el) return;
    el.value = "";
    el.placeholder = configured ? `Tersimpan (${masked}) · isi untuk ubah` : fallback;
  };
  setMaskedPlaceholder("setGroqKey", cfg.groq_configured, cfg.groq_key_masked, "gsk_... (kosongkan jika tetap)");
  setMaskedPlaceholder("setOpenRouterKey", cfg.openrouter_configured, cfg.openrouter_key_masked, "sk-or-v1-... (kosongkan jika tetap)");
  setMaskedPlaceholder("setDeepseekKey", cfg.deepseek_configured, cfg.deepseek_key_masked, "sk-... (kosongkan jika tetap)");
  setMaskedPlaceholder("setAnthropicKey", cfg.anthropic_configured, cfg.anthropic_key_masked, "sk-ant-... (kosongkan jika tetap)");
  setMaskedPlaceholder("setOpenAiKey", cfg.openai_configured, cfg.openai_key_masked, "sk-... (kosongkan jika tetap)");

  if ($("setGroqModel")) $("setGroqModel").value = cfg.groq_model || "llama-3.3-70b-versatile";
  if ($("setOpenRouterModel")) $("setOpenRouterModel").value = cfg.openrouter_model || "deepseek/deepseek-chat-v3-0324:free";
  if ($("setDeepseekModel")) $("setDeepseekModel").value = cfg.deepseek_model || "deepseek-chat";
  if ($("setAnthropicModel")) $("setAnthropicModel").value = cfg.anthropic_model || "claude-3-5-haiku-latest";
  if ($("setOpenAiModel")) $("setOpenAiModel").value = cfg.openai_model || "gpt-4o-mini";
  if ($("setOpenAiBaseUrl")) $("setOpenAiBaseUrl").value = cfg.openai_base_url || "https://api.openai.com/v1";

  if ($("setLabelingMode")) $("setLabelingMode").value = cfg.labeling_mode || "triple_barrier";
  if ($("setAlphaFeatures")) $("setAlphaFeatures").checked = Boolean(cfg.enable_alpha_features ?? true);
  if ($("setProbCalib")) $("setProbCalib").checked = Boolean(cfg.enable_prob_calibration ?? true);
  $("setEnableDeriv").checked = Boolean(cfg.enable_derivatives_features);
  $("setEnableXgb").checked = Boolean(cfg.enable_ensemble_xgb);
  $("setEnableRegime").checked = Boolean(cfg.enable_regime_switching);
  $("setAutoRetrain").checked = Boolean(cfg.auto_retrain_enabled);
  if ($("setModelQualityGate")) $("setModelQualityGate").checked = Boolean(cfg.enable_model_quality_gate ?? true);
  if ($("setHistoryBars")) $("setHistoryBars").value = cfg.history_bars ?? 3000;
  if ($("setMinModelAuc")) $("setMinModelAuc").value = cfg.min_model_oos_auc ?? 0.51;
  if ($("setMaxModelBrier")) $("setMaxModelBrier").value = cfg.max_model_brier_score ?? 0.26;
  $("setLgbmWeight").value = cfg.lgbm_weight ?? 0.55;
  $("setRetrainDays").value = cfg.retrain_interval_days ?? 7;
  $("setDriftDrop").value = Math.round((cfg.drift_accuracy_drop_pct ?? 0.08) * 100);

  $("setExecMode").value = cfg.execution_mode || "PAPER_LOCAL";
  if ($("setMarketType")) $("setMarketType").value = cfg.market_type || "spot";
  if ($("setFuturesLev")) $("setFuturesLev").value = cfg.futures_leverage ?? 1;
  if ($("setEnableShort")) $("setEnableShort").checked = Boolean(cfg.enable_short_selling ?? false);
  $("setTestnetExchange").value = cfg.testnet_exchange || "binance";
  $("setTestnetKey").value = "";
  $("setTestnetSecret").value = "";
  if ($("setOrderType")) $("setOrderType").value = cfg.order_type || "MARKET";
  if ($("setMaxSpread")) $("setMaxSpread").value = ((cfg.max_spread_pct ?? 0.0035) * 100).toFixed(2);
  if ($("setNativeSlTp")) $("setNativeSlTp").checked = Boolean(cfg.enable_exchange_native_sl_tp ?? true);
  if ($("setUserDataWs")) $("setUserDataWs").checked = Boolean(cfg.enable_user_data_ws ?? true);
  if ($("setWsStream")) $("setWsStream").checked = Boolean(cfg.enable_ws_market_stream ?? true);
  if ($("setAutoBackup")) $("setAutoBackup").checked = Boolean(cfg.auto_backup_enabled ?? true);

  $("setTgToken").value = "";
  $("setTgChat").value = cfg.telegram_chat_id || "";
  if ($("setTgCommands")) $("setTgCommands").checked = Boolean(cfg.enable_telegram_commands ?? true);
  $("setDiscordUrl").value = "";
  $("setNotifyTrade").checked = Boolean(cfg.notify_on_trade);
  $("setNotifyVeto").checked = Boolean(cfg.notify_on_veto);
  $("setNotifyRisk").checked = Boolean(cfg.notify_on_risk_alert);
  $("setNotifyDaily").checked = Boolean(cfg.notify_daily_summary);

  $("setExchange").value = cfg.exchange_id || "binance";
  $("setWatchlist").value = (cfg.watchlist || []).join(",");
  $("setTimeframe").value = cfg.timeframe || "1h";
  $("setPollInterval").value = cfg.poll_interval_seconds;
  $("setBuyThr").value = cfg.buy_prob_threshold;
  $("setSellThr").value = cfg.sell_prob_threshold;
  if ($("setAutoScanner")) $("setAutoScanner").checked = Boolean(cfg.enable_auto_scanner ?? false);
  if ($("setScannerTopN")) $("setScannerTopN").value = cfg.scanner_top_n ?? 4;
  if ($("setScannerMinVol")) {
    $("setScannerMinVol").value = Math.round((cfg.scanner_min_volume_usd ?? 25000000) / 1000000);
  }
  $("setRiskPct").value = (cfg.risk_per_trade_pct * 100).toFixed(2);
  $("setMaxPosPct").value = (cfg.max_position_pct * 100).toFixed(1);
  $("setMaxOpen").value = cfg.max_open_positions;
  $("setAtrSl").value = cfg.atr_sl_mult;
  $("setAtrTp").value = cfg.atr_tp_mult;
  $("setEnablePartialTp").checked = Boolean(cfg.enable_partial_tp ?? true);
  $("setBeOnTp1").checked = Boolean(cfg.move_sl_to_breakeven_on_tp1 ?? true);
  $("setPartialTpRatio").value = Math.round((cfg.partial_tp_ratio ?? 0.5) * 100);
  $("setAtrTp1").value = cfg.atr_tp1_mult ?? 1.5;
  $("setDailyLoss").value = (cfg.max_daily_loss_pct * 100).toFixed(1);
  $("setMaxDd").value = (cfg.max_total_drawdown_pct * 100).toFixed(1);
  if ($("setStaleSec")) $("setStaleSec").value = cfg.max_data_staleness_sec ?? 300;
  if ($("setMaxConsecLoss")) $("setMaxConsecLoss").value = cfg.max_consecutive_losses ?? 3;
  if ($("setLossCooldown")) $("setLossCooldown").value = cfg.loss_cooldown_minutes ?? 120;
  if ($("setCorrGuard")) $("setCorrGuard").checked = Boolean(cfg.enable_correlation_guard ?? true);
  if ($("setMaxCorr")) $("setMaxCorr").value = cfg.max_pair_correlation ?? 0.85;
  if ($("setMaxHeat")) $("setMaxHeat").value = ((cfg.max_portfolio_heat_pct ?? 0.06) * 100).toFixed(1);
  if ($("setBayesianFusion")) $("setBayesianFusion").checked = Boolean(cfg.enable_bayesian_fusion ?? true);
  if ($("setStrategyCrew")) $("setStrategyCrew").checked = Boolean(cfg.enable_strategy_crew ?? true);
  if ($("setEnableEvGate")) $("setEnableEvGate").checked = Boolean(cfg.enable_ev_gate ?? true);
  if ($("setMinEvEdgePct")) $("setMinEvEdgePct").value = ((cfg.min_ev_edge_pct ?? 0.0005) * 100).toFixed(2);
  if ($("setEnableKelly")) $("setEnableKelly").checked = Boolean(cfg.enable_kelly_sizing ?? false);
  if ($("setKellyFraction")) $("setKellyFraction").value = cfg.kelly_fraction ?? 0.25;
  if ($("setEnableVetting")) $("setEnableVetting").checked = Boolean(cfg.enable_microstructure_vetting ?? true);
  if ($("setVettingMinDepth")) $("setVettingMinDepth").value = cfg.vetting_min_depth_usd ?? 25000;
  if ($("setVettingMaxFunding")) $("setVettingMaxFunding").value = ((cfg.vetting_max_abs_funding ?? 0.0015) * 100).toFixed(2);
  if ($("setWhipsawLimit")) $("setWhipsawLimit").value = cfg.whipsaw_sl_limit ?? 2;
  if ($("setWhipsawCooldown")) $("setWhipsawCooldown").value = cfg.whipsaw_cooldown_minutes ?? 90;
  if ($("setMacroGuard")) $("setMacroGuard").checked = Boolean(cfg.enable_macro_calendar_guard ?? true);
  if ($("setMacroBlackoutMin")) $("setMacroBlackoutMin").value = cfg.macro_blackout_minutes ?? 30;
  syncSettingsToggleDependencies();
  markSettingsDirty(false);
}

function renderOpsHealth(ops) {
  if (!ops) return;
  const up = Number(ops.uptime_sec || 0);
  const h = Math.floor(up / 3600);
  const m = Math.floor((up % 3600) / 60);
  const s = up % 60;
  if ($("opsUptime")) $("opsUptime").textContent = h > 0 ? `${h}h ${m}m` : `${m}m ${s}s`;
  if ($("opsDbSize")) $("opsDbSize").textContent = `${Number(ops.db_size_kb || 0).toFixed(1)} KB`;
  if ($("opsLossStreak")) $("opsLossStreak").textContent = `${ops.consecutive_losses || 0}${ops.loss_cooldown_until ? " (COOLDOWN)" : ""}`;
  const lastBk = ops.last_backup || (ops.backups && ops.backups[0]);
  if ($("opsLastBackup")) $("opsLastBackup").textContent = lastBk ? `${fmtShortTime(lastBk.created_at)} (${lastBk.size_kb} KB)` : "NONE";

  const badge = $("opsHealthBadge");
  if (badge) {
    const stale = (ops.stale_data_symbols || []).length > 0;
    badge.className = stale || ops.loss_cooldown_until ? "stamp stamp-warn" : "stamp stamp-pos";
    badge.textContent = stale ? "STALE DATA" : ops.loss_cooldown_until ? "COOLDOWN" : "HEALTHY";
  }

  const wsFeed = $("wsFeedBadge");
  if (wsFeed && ops.ws_stream) {
    if (ops.ws_stream.connected) {
      wsFeed.className = "stamp stamp-pos";
      wsFeed.innerHTML = `<i class="led"></i>${(ops.ws_stream.provider || "WS").toUpperCase()}`;
    } else {
      wsFeed.className = "stamp stamp-muted";
      wsFeed.textContent = "POLLING";
    }
  }

  const userWsBadge = $("userWsBadge");
  if (userWsBadge && ops.user_ws_stream) {
    if (ops.user_ws_stream.connected) {
      userWsBadge.className = "stamp stamp-pos";
      userWsBadge.innerHTML = `<i class="led"></i>LIVE`;
    } else if (ops.user_ws_stream.active ?? ops.user_ws_stream.should_run) {
      userWsBadge.className = "stamp stamp-tech";
      userWsBadge.textContent = "READY";
    } else {
      userWsBadge.className = "stamp stamp-muted";
      userWsBadge.textContent = "IDLE";
    }
  }

  const tgBadge = $("tgBotStatusBadge");
  if (tgBadge && ops.telegram_bot) {
    if (ops.telegram_bot.running) {
      tgBadge.className = "stamp stamp-pos";
      tgBadge.innerHTML = `<i class="led"></i>2-WAY LIVE`;
    } else if (ops.telegram_bot.enabled && ops.telegram_bot.configured) {
      tgBadge.className = "stamp stamp-tech";
      tgBadge.textContent = "2-WAY READY";
    } else {
      tgBadge.className = "stamp stamp-muted";
      tgBadge.textContent = "2-WAY OFF";
    }
  }
  if (ops.ai_providers) {
    renderAiChainStamps(ops.ai_providers);
  }
  if (ops.last_scanner) {
    renderScannerResults(ops.last_scanner);
  }
  if (ops.readiness) {
    renderLiveReadinessGate(ops.readiness);
  }
}

function renderLiveReadinessGate(rep) {
  const badge = $("readinessScoreBadge");
  const grid = $("readinessChecklistGrid");
  if (!rep) return;
  if (badge) {
    badge.textContent = `${rep.passed_count || 0}/${rep.total_count || 6} SYARAT SIAP`;
    badge.className = `stamp ${rep.ready_for_live ? "stamp-pos" : "stamp-warn"}`;
  }
  if (!grid) return;
  const checks = rep.checks || [];
  if (!checks.length) {
    grid.innerHTML = `<div class="empty-box">Menunggu data kesiapan produksi...</div>`;
    return;
  }
  grid.innerHTML = checks
    .map((c) => {
      const pass = Boolean(c.passed);
      return `
        <div class="readiness-item ${pass ? "is-pass" : "is-fail"}">
          <div>
            <div><strong>${pass ? "✓" : "○"} ${escapeHtml(c.label)}</strong></div>
            <div class="text-muted">${escapeHtml(c.value || "")}</div>
          </div>
          <span class="stamp ${pass ? "stamp-pos" : "stamp-warn"}">${pass ? "SIAP" : "BELUM"}</span>
        </div>
      `;
    })
    .join("");
}

function renderScannerResults(data) {
  const wrap = $("scannerResultWrap");
  const body = $("scannerResultBody");
  if (!wrap || !body) return;
  const cands = data?.candidates || [];
  if (!cands.length) {
    wrap.classList.add("hidden");
    return;
  }
  wrap.classList.remove("hidden");
  body.innerHTML = cands
    .slice(0, 8)
    .map((c) => {
      const chg = Number(c.change_24h_pct || 0);
      const cls = chg >= 0 ? "text-pos" : "text-neg";
      const volM = (Number(c.quote_volume_usd || 0) / 1000000).toFixed(0);
      const bCls = c.bias === "BULLISH" ? "stamp-pos" : c.bias === "BEARISH" ? "stamp-neg" : "stamp-muted";
      return `
        <tr>
          <td><strong class="mono">${escapeHtml(c.symbol)}</strong></td>
          <td class="mono num">${fmtPrice(c.price)}</td>
          <td class="mono num ${cls}">${chg >= 0 ? "+" : ""}${chg.toFixed(2)}%</td>
          <td class="mono num text-muted">$${volM}M</td>
          <td class="mono num"><strong>${Number(c.score || 0).toFixed(1)}</strong></td>
          <td><span class="stamp ${bCls}">${escapeHtml(c.bias || "NEUTRAL")}</span></td>
        </tr>
      `;
    })
    .join("");
}

async function loadOpsHealth() {
  try {
    const ops = await apiFetch("/api/ops/health");
    renderOpsHealth(ops);
  } catch {
    // non-fatal
  }
}

/* ==================== Data Loaders ==================== */

function syncTimeframePills(tf) {
  let matchedPill = false;
  document.querySelectorAll(".tf-pill").forEach((b) => {
    const isHit = b.dataset.tf === tf;
    if (isHit) matchedPill = true;
    b.classList.toggle("active", isHit);
  });
  const sel = $("chartTimeframe");
  if (sel) {
    if (sel.value !== tf) sel.value = tf;
    sel.classList.toggle("is-custom-active", !matchedPill);
  }
}

function notifyWsFocusSymbol(sym) {
  if (state.ws && state.ws.readyState === WebSocket.OPEN && sym) {
    try {
      state.ws.send(JSON.stringify({ type: "focus_symbol", symbol: sym }));
    } catch {
      // ignore send errors
    }
  }
}

function applyChartOverlayVisibility() {
  const showEma = Boolean($("chkChartEma")?.checked ?? true);
  const showBb = Boolean($("chkChartBb")?.checked ?? false);
  const showVwap = Boolean($("chkChartVwap")?.checked ?? false);
  const showRsi = Boolean($("chkChartRsi")?.checked ?? false);
  if (state.charts.ema21Series) state.charts.ema21Series.applyOptions({ visible: showEma });
  if (state.charts.ema50Series) state.charts.ema50Series.applyOptions({ visible: showEma });
  if (state.charts.bbUpperSeries) state.charts.bbUpperSeries.applyOptions({ visible: showBb });
  if (state.charts.bbLowerSeries) state.charts.bbLowerSeries.applyOptions({ visible: showBb });
  if (state.charts.vwapSeries) state.charts.vwapSeries.applyOptions({ visible: showVwap });
  const rsiWrap = $("rsiSubChartWrap");
  if (rsiWrap) {
    rsiWrap.classList.toggle("hidden", !showRsi);
    if (showRsi) {
      resizeCharts();
      const range = state.charts.main?.timeScale().getVisibleLogicalRange();
      if (range && state.charts.rsiChart) {
        try {
          state.charts.rsiChart.timeScale().setVisibleLogicalRange(range);
        } catch {
          // ignore
        }
      }
    }
  }
  syncPositionPriceLines();
}

async function loadMarketChart() {
  const sym = $("chartSymbol").value;
  const tf = $("chartTimeframe").value;
  const reqId = ++state.chartReqId;
  state.selectedSymbol = sym;
  state.selectedTimeframe = tf;
  if ($("alertTargetSymbolTag")) $("alertTargetSymbolTag").textContent = sym;
  state.prevObAsks.clear();
  state.prevObBids.clear();
  syncTimeframePills(tf);
  notifyWsFocusSymbol(sym);
  updateChartBarCountdown();

  try {
    const data = await apiFetch(
      `/api/market?symbol=${encodeURIComponent(sym)}&timeframe=${encodeURIComponent(tf)}&limit=300`
    );
    if (reqId !== state.chartReqId) return;
    state.lastChartData = data;
    if (state.charts.candleSeries && data.candles.length) {
      const refClose = Number(data.candles[data.candles.length - 1].close || 100);
      const pxPrec = refClose < 0.05 ? 6 : refClose < 2 ? 5 : refClose < 50 ? 4 : 2;
      state.charts.candleSeries.applyOptions({
        priceFormat: { type: "price", precision: pxPrec, minMove: Number(Math.pow(10, -pxPrec).toFixed(pxPrec)) },
      });
      state.charts.main?.timeScale().applyOptions({
        secondsVisible: tf === "1s",
        timeVisible: !["1d", "3d", "1w", "1M"].includes(tf),
      });
      state.candleByTime.clear();
      for (const c of data.candles) {
        state.candleByTime.set(c.time, c);
      }
      state.lastCandle = { ...data.candles[data.candles.length - 1] };
      state.charts.candleSeries.setData(data.candles);
      if (state.charts.volumeSeries) {
        state.charts.volumeSeries.setData(
          data.candles.map((c) => ({
            time: c.time,
            value: Number(c.volume || 0),
            color: c.close >= c.open ? "rgba(22, 199, 132, 0.22)" : "rgba(234, 67, 89, 0.22)",
          }))
        );
      }
      state.charts.ema21Series.setData(data.ema21);
      state.charts.ema50Series.setData(data.ema50);
      if (state.charts.bbUpperSeries) state.charts.bbUpperSeries.setData(data.bbUpper || []);
      if (state.charts.bbLowerSeries) state.charts.bbLowerSeries.setData(data.bbLower || []);
      if (state.charts.vwapSeries) state.charts.vwapSeries.setData(data.vwap || []);
      if (state.charts.rsiSeries) {
        const rsiArr = data.rsi14 || [];
        state.charts.rsiSeries.setData(rsiArr);
        if ($("rsiLiveSubVal") && rsiArr.length) {
          const lastRsi = Number(rsiArr[rsiArr.length - 1].value);
          $("rsiLiveSubVal").textContent = Number.isFinite(lastRsi) ? lastRsi.toFixed(1) : "--";
          $("rsiLiveSubVal").className = lastRsi >= 70 ? "text-neg" : lastRsi <= 30 ? "text-pos" : "text-accent";
        }
      }
      state.charts.candleSeries.setMarkers(data.markers || []);
      applyChartOverlayVisibility();
      state.charts.main.timeScale().fitContent();
      renderChartCrosshairHud(state.lastCandle);
    }

    const tech = data.technicals || {};
    const deriv = data.derivatives || {};
    const reg = data.regime || {};

    const qCur = data.instrument?.quote_currency || inferQuoteCurrency(sym);
    if (tech.close) {
      state.quoteMeta[sym] = {
        price: tech.close,
        changePct: computeCandleDeltaPct(data.candles),
        badge: data.instrument?.badge || inferInstrumentBadge(sym),
        quoteCurrency: qCur,
      };
      renderSidebarWatchlist(state.summary?.watchlist || ["BTC/USDT", "ETH/USDT", "SOL/USDT"], state.summary?.latest_scans || []);
      if (state.sentinel && typeof state.sentinel.setTelemetryContext === "function") {
        state.sentinel.setTelemetryContext({
          symbol: sym,
          price: Number(tech.close),
          regime: reg.current || "",
          signal: data.latest_scan?.signal || "",
          probUp: data.latest_scan?.prob_up ?? null,
          crew: data.latest_scan?.crew_strategy || "",
          evNetPct: data.latest_scan?.ev_evaluation?.expected_value_pct ?? null,
        });
      }
    }

    $("livePriceTag").textContent = fmtPrice(tech.close, qCur);
    const regPill = $("regimePill");
    const regName = reg.current || "SIDEWAYS";
    regPill.textContent = regName;
    regPill.className = `stamp ${
      regName === "TRENDING_UP"
        ? "stamp-pos"
        : regName === "TRENDING_DOWN" || regName === "HIGH_VOLATILITY"
        ? "stamp-neg"
        : "stamp-warn"
    }`;

    $("techRsi").textContent = tech.rsi_14 ?? "--";
    $("techAdx").textContent = tech.adx_14 ?? "--";
    $("techAtr").textContent = tech.atr_pct != null ? `${tech.atr_pct}%` : "--";

    const fundEl = $("techFunding");
    const fPct = Number(deriv.funding_rate_pct || 0);
    fundEl.textContent = `${fPct >= 0 ? "+" : ""}${fPct.toFixed(4)}%`;
    fundEl.className = `t-val mono ${fPct > 0.03 ? "text-neg" : fPct < 0 ? "text-pos" : ""}`;

    const oiChg = Number(deriv.oi_change_24h_pct || 0);
    $("techOi").textContent = `${fmtCompactUsd(deriv.open_interest_usd)} (${fmtPct(oiChg)})`;

    const fngVal = Math.max(0, Math.min(100, Number(deriv.fear_greed_value ?? tech.fear_greed ?? 50)));
    const fngEl = $("techFng");
    fngEl.textContent = `${fngVal} · ${(deriv.fear_greed_label || "Neutral").toUpperCase()}`;
    fngEl.className = `t-val mono ${fngVal <= 25 ? "text-neg" : fngVal >= 75 ? "text-pos" : ""}`;
    const fngBar = $("fngBarFill");
    if (fngBar) {
      fngBar.style.width = `${fngVal}%`;
      fngBar.style.background = fngVal <= 25 ? PALETTE.neg : fngVal >= 75 ? PALETTE.pos : PALETTE.accent;
    }

    const scan = data.latest_scan;
    const splitEl = $("techEnsSplit");
    const mlEl = $("techMlSignal");
    const lgbBar = $("ensLgbBar");
    const xgbBar = $("ensXgbBar");
    if (scan) {
      const lgbP = Math.round(scan.lgbm_prob * 100);
      const xgbP = Math.round(scan.xgb_prob * 100);
      splitEl.textContent = `${lgbP}% / ${xgbP}%`;
      if (lgbBar) lgbBar.style.width = `${lgbP}%`;
      if (xgbBar) xgbBar.style.width = `${xgbP}%`;
      mlEl.textContent = `${scan.signal} (${(scan.prob_up * 100).toFixed(1)}%)`;
      mlEl.className = `t-val mono ${scan.signal === "BUY" ? "text-pos" : scan.signal === "SELL" ? "text-neg" : "text-muted"}`;
    } else {
      splitEl.textContent = "AWAITING SCAN";
      if (lgbBar) lgbBar.style.width = "0%";
      if (xgbBar) xgbBar.style.width = "0%";
      mlEl.textContent = "AWAITING SCAN";
      mlEl.className = "t-val mono text-muted";
    }
    renderMiniOrderBook(data.orderbook, scan);
    renderRecentTrades(data.recent_trades || [], sym);
    if (data.ticker_24h) {
      renderMarket24hStats(data.ticker_24h, sym);
    }
  } catch (err) {
    toast(`Gagal memuat chart ${sym}: ${err.message}`, "err");
  }
}

async function loadAllLiveData(refreshPrices = false) {
  try {
    const [summary, tradesRes, logsRes, eqRes] = await Promise.all([
      apiFetch(`/api/status?refresh=${refreshPrices}`),
      apiFetch("/api/trades?limit=50"),
      apiFetch("/api/ai-logs?limit=40"),
      apiFetch("/api/equity?limit=300"),
    ]);
    renderSummary(summary);
    renderTrades(tradesRes.trades || []);
    renderAiLogs(logsRes.logs || []);
    renderPaperEquity(eqRes.snapshots || []);
  } catch (err) {
    toast(`Gagal sinkronisasi status: ${err.message}`, "err");
  }
}

async function loadNews() {
  const reqId = ++state.newsReqId;
  try {
    const res = await apiFetch(`/api/news?symbol=${encodeURIComponent(state.selectedSymbol)}&limit=8`);
    if (reqId !== state.newsReqId) return;
    renderNews(res.items || []);
  } catch {
    if (reqId === state.newsReqId) renderNews([]);
  }
}

async function refreshLiveViews(refreshPrices = false) {
  if (state.liveRefreshPromise) return state.liveRefreshPromise;
  state.liveRefreshPromise = Promise.all([loadAllLiveData(refreshPrices), loadMarketChart()]).finally(() => {
    state.liveRefreshPromise = null;
  });
  return state.liveRefreshPromise;
}

async function loadAnalytics() {
  try {
    const data = await apiFetch("/api/analytics/overview");
    renderAnalytics(data);
  } catch (err) {
    toast(`Gagal memuat analitik AI: ${err.message}`, "err");
  }
}

async function loadQuantTelemetry(refreshCorrelation = false) {
  try {
    const qt = await apiFetch(`/api/quant/telemetry?refresh_correlation=${refreshCorrelation}`);
    renderQuantTelemetry(qt);
  } catch (err) {
    toast(`Gagal memuat telemetri quant: ${err.message}`, "err");
  }
}

async function loadModelsAndDrift() {
  try {
    const [modelsRes, driftRes] = await Promise.all([apiFetch("/api/models"), apiFetch("/api/ml/drift")]);
    renderModels(modelsRes.models || []);
    renderDriftOverview(driftRes);
  } catch (err) {
    toast(`Gagal memuat model & drift monitor: ${err.message}`, "err");
  }
}

async function loadSettings() {
  try {
    const cfg = await apiFetch("/api/settings");
    populateSettingsForm(cfg);
  } catch (err) {
    toast(`Gagal memuat pengaturan: ${err.message}`, "err");
  }
}

/* ==================== Navigation & Actions ==================== */

async function switchTab(tab) {
  const targetBtn = document.querySelector(`.tab-btn[data-tab="${tab}"]`);
  if (!targetBtn) return;

  document.querySelectorAll(".tab-btn").forEach((b) => b.classList.remove("active"));
  document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
  targetBtn.classList.add("active");
  state.activeTab = tab;
  $(`tab-${tab}`).classList.add("active");

  if (targetBtn.dataset.code) $("activeViewCode").textContent = targetBtn.dataset.code;
  if (targetBtn.dataset.title) $("activeViewTitle").textContent = targetBtn.dataset.title;
  if (targetBtn.dataset.sub) $("activeViewSub").textContent = targetBtn.dataset.sub;

  setTimeout(() => {
    resizeCharts();
    if (tab === "portfolio" && state.charts.paperEq) {
      state.charts.paperEq.timeScale().fitContent();
    }
    if (state.sentinel && state.sentinel.roamEnabled) {
      state.sentinel._collectWaypoints();
    }
  }, 60);
  if (tab === "portfolio") await loadQuantTelemetry(false);
  if (tab === "intelligence") await Promise.all([loadNews(), loadAllLiveData(false)]);
  if (tab === "analytics") await loadAnalytics();
  if (tab === "models") await loadModelsAndDrift();
  if (tab === "settings") {
    await Promise.all([loadSettings(), loadOpsHealth()]);
  }
}

async function closePosition(symbol, closeRatio = 1.0) {
  const ratio = Math.max(0.05, Math.min(1.0, Number(closeRatio || 1.0)));
  const isPartial = ratio < 0.99;
  const pctLabel = Math.round(ratio * 100);
  const confirmed = await openConfirmModal(
    isPartial ? `Tutup ${pctLabel}% Posisi ${symbol}?` : `Tutup Posisi ${symbol}?`,
    isPartial
      ? `${pctLabel}% dari posisi terbuka ${symbol} akan ditutup sekarang; sisa posisi tetap dijaga SL.`
      : `Posisi terbuka ${symbol} akan segera ditutup pada harga pasar saat ini.`
  );
  if (!confirmed) return;
  try {
    const res = await apiFetch(`/api/positions/${encodeURIComponent(symbol)}/close`, {
      method: "POST",
      body: JSON.stringify({ close_ratio: ratio }),
    });
    toast(
      `${isPartial ? `Partial ${pctLabel}%` : "Posisi"} ${symbol} ditutup (${fmtPct(res.trade.realized_pnl_pct)})`,
      "ok"
    );
    await refreshLiveViews(false);
  } catch (err) {
    toast(`Gagal menutup posisi: ${err.message}`, "err");
  }
}

async function lockBreakEvenPosition(symbol) {
  try {
    const res = await apiFetch(`/api/positions/${encodeURIComponent(symbol)}`, {
      method: "PATCH",
      body: JSON.stringify({ move_to_breakeven: true }),
    });
    if (res.summary) renderSummary(res.summary);
    toast(`Break-Even dikunci pada ${symbol} (SL -> ${fmtPrice(res.stop_loss, inferQuoteCurrency(symbol))}).`, "ok");
  } catch (err) {
    toast(`Gagal kunci Break-Even: ${err.message}`, "err");
  }
}

let _editingPositionSym = null;
function openEditPositionModal(symbol) {
  const pos = (state.summary?.positions || []).find((p) => p.symbol === symbol);
  if (!pos) return;
  _editingPositionSym = symbol;
  const qCur = pos.quote_currency || inferQuoteCurrency(symbol);
  if ($("editPosTitle")) $("editPosTitle").textContent = `Edit SL / TP · ${symbol} (${pos.side})`;
  if ($("editPosMeta")) {
    $("editPosMeta").innerHTML = `Entry: <strong>${fmtPrice(pos.entry_price, qCur)}</strong> · Mark: <strong>${fmtPrice(pos.mark_price, qCur)}</strong> · Broker: <strong>${escapeHtml(pos.broker_mode)}</strong>`;
  }
  if ($("editPosSlInput")) $("editPosSlInput").value = Number(pos.stop_loss || 0);
  if ($("editPosTpInput")) $("editPosTpInput").value = Number(pos.take_profit || 0);
  $("editPosModal")?.classList.remove("hidden");
}

function closeEditPositionModal() {
  _editingPositionSym = null;
  $("editPosModal")?.classList.add("hidden");
}

async function cancelOpenOrder(clientOrderId) {
  const confirmed = await openConfirmModal(
    "Batalkan Limit GTC Order?",
    "Order menunggu di buku bursa akan dibatalkan dan margin yang tertahan dikembalikan ke Cash Free."
  );
  if (!confirmed) return;
  try {
    const res = await apiFetch(`/api/orders/${encodeURIComponent(clientOrderId)}`, { method: "DELETE" });
    if (res.summary) renderSummary(res.summary);
    await refreshLiveViews(false);
    toast(res.already_filled ? "Order ternyata sudah terisi dan dipromosikan ke Posisi!" : "Open Order GTC dibatalkan.", "ok");
  } catch (err) {
    toast(`Gagal membatalkan order: ${err.message}`, "err");
  }
}

async function createPriceAlert() {
  const sym = $("chartSymbol")?.value || state.selectedSymbol || "BTC/USDT";
  const condition = $("alertConditionSelect")?.value || "ABOVE";
  const target = Number($("alertTargetPrice")?.value || 0);
  const note = ($("alertNoteInput")?.value || "").trim();
  if (!Number.isFinite(target) || target <= 0) {
    toast("Masukkan target harga alert > 0.", "err");
    return;
  }
  try {
    const res = await apiFetch("/api/alerts", {
      method: "POST",
      body: JSON.stringify({ symbol: sym, condition, target_price: target, note }),
    });
    if ($("alertTargetPrice")) $("alertTargetPrice").value = "";
    if ($("alertNoteInput")) $("alertNoteInput").value = "";
    if (state.summary) {
      state.summary.price_alerts = res.alerts || [];
      renderPriceAlerts(state.summary.price_alerts);
      syncPositionPriceLines();
    }
    toast(`Price alert ${sym} (${condition} ${target}) terpasang.`, "ok");
  } catch (err) {
    toast(`Gagal memasang alert: ${err.message}`, "err");
  }
}

async function deletePriceAlert(alertId) {
  try {
    const res = await apiFetch(`/api/alerts/${encodeURIComponent(alertId)}`, { method: "DELETE" });
    if (state.summary) {
      state.summary.price_alerts = res.alerts || [];
      renderPriceAlerts(state.summary.price_alerts);
      syncPositionPriceLines();
    }
    toast("Price alert dihapus.", "info");
  } catch (err) {
    toast(`Gagal menghapus alert: ${err.message}`, "err");
  }
}

function renderAiProbeReport(report) {
  const box = $("aiProbeReportBox");
  if (!box) return;
  const rows = report?.results || [];
  if (!rows.length) {
    box.classList.add("hidden");
    return;
  }
  box.classList.remove("hidden");
  box.innerHTML = rows
    .map((r) => {
      const badge = r.ok
        ? `<span class="stamp stamp-pos">OK · ${r.latency_ms}ms</span>`
        : `<span class="stamp stamp-neg">GAGAL</span>`;
      const suggestBtn =
        !r.ok && r.suggested_model
          ? `<button type="button" class="btn btn-secondary btn-xs btn-apply-ai-model" data-ai-prov="${escapeHtml(r.provider)}" data-ai-model="${escapeHtml(r.suggested_model)}">Pakai ${escapeHtml(r.suggested_model)}</button>`
          : "";
      const errTxt = !r.ok && r.error ? `<span class="text-neg" style="max-width:440px;overflow:hidden;text-overflow:ellipsis;">${escapeHtml(r.error)}</span>` : "";
      return `
        <div class="ai-probe-row">
          <div>${badge} <strong>${escapeHtml(String(r.provider || "").toUpperCase())}</strong> <span class="text-muted">(${escapeHtml(r.model || "")})</span></div>
          <div class="head-inline">${errTxt}${suggestBtn}</div>
        </div>
      `;
    })
    .join("");
}

function pushSentinelTape(tag, message, tone = "muted") {
  const nowStr = new Date().toLocaleTimeString("id-ID", {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
  state.sentinelTape.unshift({ ts: nowStr, tag, message, tone });
  if (state.sentinelTape.length > 4) state.sentinelTape.length = 4;

  const tapeEl = $("sentinelTape");
  if (!tapeEl) return;
  tapeEl.innerHTML = state.sentinelTape
    .map((item) => {
      const cls =
        item.tone === "pos"
          ? "text-pos"
          : item.tone === "neg"
          ? "text-neg"
          : item.tone === "accent"
          ? "text-accent"
          : "text-muted";
      return `<div class="tape-row"><span class="${cls}">[${escapeHtml(item.ts)} ${escapeHtml(item.tag)}]</span> ${escapeHtml(item.message)}</div>`;
    })
    .join("");
}

function triggerPriceFlash(el, dir) {
  if (!el || !dir) return;
  el.classList.remove("flash-up", "flash-down");
  void el.offsetWidth;
  el.classList.add(dir > 0 ? "flash-up" : "flash-down");
}

function syncSentinelBadge(overrideMode = null) {
  const badge = $("sentinelStateBadge");
  if (!badge || !state.sentinel) return;
  const mode = overrideMode || state.sentinel.mode || "STANDBY";
  if (mode === "LOCKDOWN") {
    badge.className = "stamp stamp-neg";
    badge.innerHTML = `<i class="led"></i>LOCKDOWN`;
  } else if (mode === "PATROL" || mode === "EXECUTING") {
    badge.className = "stamp stamp-pos";
    badge.innerHTML = `<i class="led"></i>${escapeHtml(mode)}`;
  } else if (mode === "SCANNING" || mode === "AI_VALIDATING") {
    badge.className = "stamp stamp-warn";
    badge.innerHTML = `<i class="led"></i>${mode === "SCANNING" ? "SCANNING" : "AI CHECK"}`;
  } else {
    badge.className = "stamp stamp-warn";
    badge.innerHTML = `<i class="led"></i>STANDBY`;
  }
}

function updateSentinelClock() {
  renderLiveAiCooldownStrip();
  if (state.sentinel && $("sentinelTickRate")) {
    $("sentinelTickRate").textContent = String(state.sentinel.getTicksPerMinute());
    if ($("sentinelTargetSym") && state.sentinel.inspectedLabel) {
      $("sentinelTargetSym").textContent = state.sentinel.inspectedLabel;
    }
    syncSentinelBadge();
  }

  const cdEl = $("sentinelCountdown");
  const progWrap = $("cmdCycleProgress");
  const progFill = $("cmdCycleFill");
  if (!cdEl || !progWrap || !progFill) return;

  const s = state.summary;
  if (state.isScanningCycle) {
    cdEl.textContent = "SCANNING...";
    progWrap.classList.remove("hidden");
    progFill.classList.add("is-scanning");
    return;
  }

  progFill.classList.remove("is-scanning");
  if (!s || !s.bot_running || s.kill_switch) {
    cdEl.textContent = s?.kill_switch ? "LOCKED" : "PAUSED";
    progWrap.classList.add("hidden");
    progFill.style.width = "0%";
    return;
  }

  progWrap.classList.remove("hidden");
  const interval = Math.max(10, Number(s.poll_interval_seconds || 60));
  if (!s.last_cycle_at) {
    cdEl.textContent = `~${interval}s`;
    progFill.style.width = "18%";
    return;
  }
  const elapsedSec = Math.max(0, (Date.now() - new Date(s.last_cycle_at).getTime()) / 1000);
  const remSec = Math.max(0, Math.round(interval - (elapsedSec % interval)));
  const pct = Math.min(100, Math.max(4, (((elapsedSec % interval) / interval) * 100)));
  cdEl.textContent = `${remSec}s`;
  progFill.style.width = `${pct.toFixed(1)}%`;
}

function connectWebSocket() {
  if (state.wsReconnectTimer) {
    clearTimeout(state.wsReconnectTimer);
    state.wsReconnectTimer = null;
  }
  if (state.wsPingTimer) {
    clearInterval(state.wsPingTimer);
    state.wsPingTimer = null;
  }
  if (state.ws) {
    try {
      state.ws.onclose = null;
      state.ws.close();
    } catch {
      // ignore
    }
  }
  const proto = location.protocol === "https:" ? "wss" : "ws";
  const ws = new WebSocket(`${proto}://${location.host}/ws/live`);
  state.ws = ws;

  ws.onopen = () => {
    state.wsReconnectAttempts = 0;
    const b = $("wsStatusBadge");
    b.className = "stamp stamp-pos";
    b.innerHTML = `<i class="led"></i>LIVE`;
    pushSentinelTape("WS", "Saluran telemetri real-time tersambung.", "pos");
    notifyWsFocusSymbol(state.selectedSymbol);
    state.wsPingTimer = setInterval(() => {
      if (state.ws && state.ws.readyState === WebSocket.OPEN) {
        try {
          state.ws.send("ping");
        } catch {
          // ignore send errors
        }
      }
    }, 25000);
  };

  ws.onmessage = async (ev) => {
    try {
      const msg = JSON.parse(ev.data);
      if (msg.type === "pong") return;
      if (msg.type === "orderbook_update" && msg.data?.symbol) {
        if (msg.data.symbol === state.selectedSymbol) {
          renderMiniOrderBook(msg.data);
        }
        return;
      }
      if (msg.type === "market_trade" && msg.data?.symbol) {
        if (msg.data.symbol === state.selectedSymbol) {
          prependMarketTrade(msg.data);
          updateLiveCandleBar(msg.data.symbol, msg.data.price, msg.data.qty);
        }
        return;
      }
      if (msg.type === "price_tick" && msg.data?.symbol && msg.data?.price) {
        const { symbol, price, change_24h_pct, high_24h, low_24h, volume_24h_usd } = msg.data;
        const prev = Number(state.lastTickPrices[symbol] ?? state.quoteMeta[symbol]?.price ?? price);
        const dir = price > prev ? 1 : price < prev ? -1 : 0;
        state.lastTickPrices[symbol] = price;
        state.quoteMeta[symbol] = {
          ...(state.quoteMeta[symbol] || {}),
          price,
          changePct: change_24h_pct != null ? change_24h_pct : state.quoteMeta[symbol]?.changePct,
        };
        if (symbol === state.selectedSymbol && $("livePriceTag")) {
          const tickSelCur = state.quoteMeta[symbol]?.quoteCurrency || inferQuoteCurrency(symbol);
          $("livePriceTag").textContent = fmtPrice(price, tickSelCur);
          triggerPriceFlash($("livePriceTag"), dir);
          updateLiveCandleBar(symbol, price, 0);
          renderMarket24hStats({ change_24h_pct, high_24h, low_24h, volume_24h_usd }, symbol);
          if (state.sentinel && typeof state.sentinel.setTelemetryContext === "function") {
            state.sentinel.setTelemetryContext({ symbol, price: Number(price) });
          }
        }
        const safeSymSel = CSS.escape(symbol);
        const tickCur = state.quoteMeta[symbol]?.quoteCurrency || inferQuoteCurrency(symbol);
        const row = document.querySelector(`.watch-row[data-watch-sym="${safeSymSel}"]`);
        if (row) {
          const pEl = row.querySelector(".watch-price");
          if (pEl) {
            pEl.textContent = fmtPrice(price, tickCur);
            triggerPriceFlash(pEl, dir);
          }
          const cEl = row.querySelector(".watch-chg");
          if (cEl && change_24h_pct != null) {
            cEl.textContent = fmtPct(change_24h_pct);
            cEl.className = `watch-chg mono ${change_24h_pct >= 0 ? "text-pos" : "text-neg"}`;
          }
        }
        const posRow = document.querySelector(`tr[data-pos-sym="${safeSymSel}"]`);
        if (posRow) {
          const entry = Number(posRow.dataset.entry || 0);
          const qty = Number(posRow.dataset.qty || 0);
          const pSide = String(posRow.dataset.side || "LONG").toUpperCase();
          const pLev = Math.max(1, Number(posRow.dataset.lev || 1));
          const posCur = posRow.dataset.qcur || tickCur;
          const slPx = Number(posRow.dataset.sl || 0);
          const tpPx = Number(posRow.dataset.tp || 0);
          const markEl = posRow.querySelector(".pos-mark-cell");
          const upnlEl = posRow.querySelector(".pos-upnl-cell");
          if (markEl) {
            markEl.textContent = fmtPrice(price, posCur);
            triggerPriceFlash(markEl, dir);
          }
          if (upnlEl && entry > 0 && qty > 0) {
            const uPnl = pSide === "SHORT" ? (entry - price) * qty : (price - entry) * qty;
            const uPct = (pSide === "SHORT" ? ((entry - price) / entry) * 100 : ((price - entry) / entry) * 100) * pLev;
            const cls = uPnl >= 0 ? "text-pos" : "text-neg";
            upnlEl.className = `mono num pos-upnl-cell ${cls}`;
            upnlEl.textContent = `${uPnl >= 0 ? "+" : ""}${fmtUsd(uPnl)} (${fmtPct(uPct)})`;
          }
          const proxEl = posRow.querySelector(".pos-prox-fill");
          if (proxEl && slPx > 0 && tpPx > 0 && Math.abs(tpPx - slPx) > 1e-12) {
            const raw = pSide === "SHORT" ? ((slPx - price) / (slPx - tpPx)) * 100 : ((price - slPx) / (tpPx - slPx)) * 100;
            const proxPct = Math.max(0, Math.min(100, raw));
            proxEl.style.width = `${proxPct.toFixed(1)}%`;
            proxEl.style.background = proxPct >= 60 ? "var(--pos)" : proxPct <= 30 ? "var(--neg)" : "var(--accent)";
          }
        }
        if (state.sentinel) {
          state.sentinel.onTick(symbol, price, dir);
          if ($("sentinelTickRate")) {
            $("sentinelTickRate").textContent = String(state.sentinel.getTicksPerMinute());
          }
        }
        if (window.OctaviqCrewAnim) {
          window.OctaviqCrewAnim.pulseForTick(symbol, dir);
        }
        const nowMs = Date.now();
        if (!state.lastTapeAt[symbol] || nowMs - state.lastTapeAt[symbol] >= 3500) {
          state.lastTapeAt[symbol] = nowMs;
          pushSentinelTape("TICK", `${symbol} ${fmtPrice(price)}`, dir > 0 ? "pos" : dir < 0 ? "neg" : "muted");
        }
        const wsFeed = $("wsFeedBadge");
        if (wsFeed && !wsFeed.classList.contains("stamp-pos")) {
          wsFeed.className = "stamp stamp-pos";
          wsFeed.innerHTML = `<i class="led"></i>LIVE WS`;
        }
      } else if (msg.type === "bot_activity" && msg.data) {
        const { stage, symbol, message } = msg.data;
        if (stage === "SCANNING") {
          state.isScanningCycle = true;
          setPipelineScanningPulse(true);
        }
        if (state.sentinel) {
          state.sentinel.triggerActivity(stage || "SCANNING", {
            symbol,
            note: symbol ? `${symbol} · ${stage}` : "WATCHLIST SCAN",
            targetSelector: stage === "AI_VALIDATING" ? "#crewPipelinePane" : "#decisionFunnelPane",
          });
          syncSentinelBadge(stage);
        }
        pushSentinelTape(stage || "ACTIVITY", message || `Memproses ${symbol || "watchlist"}...`, "accent");
        updateSentinelClock();
        if (window.AegisAudio) window.AegisAudio.play("scan");
      } else if (
        msg.type === "init" ||
        msg.type === "status" ||
        msg.type === "summary" ||
        msg.type === "kill_switch" ||
        msg.type === "account_reset"
      ) {
        renderSummary(msg.data);
      } else if (msg.type === "reconciliation") {
        await refreshLiveViews(false);
      } else if (
        msg.type === "cycle_complete" ||
        msg.type === "position_closed" ||
        msg.type === "position_opened" ||
        msg.type === "position_updated" ||
        msg.type === "open_order_placed" ||
        msg.type === "open_order_filled" ||
        msg.type === "open_order_canceled" ||
        msg.type === "ai_analysis"
      ) {
        if (msg.data?.summary) renderSummary(msg.data.summary);
        if (msg.type === "open_order_filled") {
          toast(`Limit GTC terisi: ${msg.data?.symbol || ""} @ ${msg.data?.entry_price || ""}`, "ok");
        }
        state.isScanningCycle = false;
        if (msg.type === "cycle_complete") {
          const evs = msg.data?.events || [];
          const evCount = evs.length;
          const actEv = evs.find((e) =>
            ["BUY_OPENED", "SHORT_OPENED", "TAKE_PROFIT", "STOP_LOSS"].includes(e.action)
          );
          const blkEv = evs.find((e) =>
            ["VETTING_BLOCKED", "EV_GATE_BLOCKED", "AI_VETOED", "CORRELATION_GUARD_BLOCKED"].includes(e.action)
          );
          if (actEv) {
            const isNeg = actEv.action === "STOP_LOSS" || actEv.action === "SHORT_OPENED";
            const evTxt = actEv.ev_net_pct != null ? ` EV ${actEv.ev_net_pct >= 0 ? "+" : ""}${actEv.ev_net_pct}%` : "";
            const note = `${actEv.strategy_id || actEv.symbol}${evTxt}`;
            if (window.OctaviqCrewAnim && actEv.strategy_id) {
              window.OctaviqCrewAnim.triggerReaction(
                actEv.strategy_id,
                actEv.action === "STOP_LOSS" ? "neg" : "pos",
                `${actEv.action}: ${actEv.symbol}`,
                4000
              );
            }
            if (state.sentinel) {
              state.sentinel.triggerActivity("EXECUTING", {
                symbol: actEv.symbol,
                sentiment: isNeg ? "neg" : "pos",
                note,
                targetSelector: "#crewPipelinePane",
              });
              if (window.AegisAudio) window.AegisAudio.play(isNeg ? "alert" : "approve");
            }
          } else if (blkEv && state.sentinel) {
            state.sentinel.triggerActivity("SCANNING", {
              symbol: blkEv.symbol,
              sentiment: "neg",
              note: `${blkEv.action.replace("_BLOCKED", "")} · ${blkEv.symbol}`,
              targetSelector: "#decisionFunnelPane",
            });
          }
          pushSentinelTape("CYCLE", `Scan selesai (${evCount} event diproses).`, actEv ? "pos" : blkEv ? "accent" : "muted");
          setTimeout(() => flashPipelineResult(msg.data?.summary?.quant_telemetry), 90);
        } else if (msg.type === "ai_analysis") {
          setPipelineScanningPulse(false);
          const dec = msg.data?.validation?.decision || "DONE";
          const tone = dec === "APPROVE" ? "pos" : dec === "VETO" ? "neg" : "accent";
          const crewSid = msg.data?.crew_selection?.strategy_id;
          if (window.OctaviqCrewAnim && crewSid) {
            window.OctaviqCrewAnim.triggerReaction(
              crewSid,
              dec === "VETO" ? "neg" : dec === "APPROVE" ? "pos" : "scan",
              `AI ${dec}: ${msg.data?.symbol || ""}`,
              3600
            );
          }
          if (state.sentinel) {
            const crewTag = crewSid || msg.data?.symbol || "";
            state.sentinel.triggerActivity(dec === "VETO" ? "SCANNING" : "EXECUTING", {
              symbol: msg.data?.symbol,
              sentiment: tone,
              note: `${crewTag} · AI ${dec}`,
              targetSelector: "#miniOrderBookPane",
            });
          }
          if (window.AegisAudio) window.AegisAudio.play(dec === "VETO" ? "alert" : "approve");
          pushSentinelTape("GEMINI", `${msg.data?.symbol || ""} -> ${dec}`, tone);
        } else if (msg.type === "position_closed") {
          const pnl = Number(msg.data?.trade?.realized_pnl || 0);
          const closedSym = msg.data?.symbol || msg.data?.trade?.symbol || "";
          const closedSid = msg.data?.trade?.strategy_id;
          if (window.OctaviqCrewAnim && closedSid) {
            window.OctaviqCrewAnim.triggerReaction(
              closedSid,
              pnl >= 0 ? "pos" : "neg",
              `${closedSym} ${pnl >= 0 ? "+" : ""}${fmtUsd(pnl)}`,
              4200
            );
          }
          if (state.sentinel) {
            state.sentinel.triggerActivity("EXECUTING", { symbol: closedSym, sentiment: pnl >= 0 ? "pos" : "neg" });
          }
          if (window.AegisAudio) window.AegisAudio.play(pnl >= 0 ? "approve" : "alert");
          pushSentinelTape("EXIT", `${closedSym} closed ${pnl >= 0 ? "+" : ""}${fmtUsd(pnl)}`, pnl >= 0 ? "pos" : "neg");
        } else if (msg.type === "position_updated") {
          syncPositionPriceLines();
          await refreshLiveViews(false);
          return;
        }
        updateSentinelClock();
        await refreshLiveViews(false);
      } else if (msg.type === "price_alert_triggered" && msg.data) {
        const al = msg.data;
        toast(`PRICE ALERT: ${al.symbol} menyentuh ${al.triggered_price} (${al.condition} ${al.target_price})`, "info");
        if (window.AegisAudio) window.AegisAudio.play("alert");
        await refreshLiveViews(false);
      } else if (msg.type === "price_alert_created") {
        await refreshLiveViews(false);
      } else if (msg.type === "user_execution" && msg.data?.event_type === "ORDER_UPDATE" && msg.data?.status === "FILLED") {
        if (state.sentinel) {
          state.sentinel.triggerActivity("EXECUTING", { symbol: msg.data.symbol, sentiment: "pos" });
        }
        if (window.AegisAudio) window.AegisAudio.play("approve");
        pushSentinelTape("FILL", `${msg.data.symbol} ${msg.data.side} @ ${fmtPrice(msg.data.avg_price)}`, "pos");
        toast(`User WS Fill: ${msg.data.symbol} ${msg.data.side} @ ${fmtPrice(msg.data.avg_price)}`, "info");
        await refreshLiveViews(false);
      } else if (msg.type === "settings_updated") {
        populateSettingsForm(msg.data);
      } else if (msg.type === "scanner_updated" && msg.data) {
        renderScannerResults(msg.data);
        if (msg.data.applied_watchlist && $("setWatchlist")) {
          $("setWatchlist").value = msg.data.applied_watchlist.join(",");
          hydrateWatchlistQuotes(msg.data.applied_watchlist);
        }
        toast(`Watchlist dirotasi via Dynamic Scanner (${(msg.data.applied_watchlist || []).join(", ")}).`, "info");
      }
    } catch {
      // ignore malformed ws message
    }
  };

  ws.onclose = (ev) => {
    if (state.wsPingTimer) {
      clearInterval(state.wsPingTimer);
      state.wsPingTimer = null;
    }
    const b = $("wsStatusBadge");
    if (b) {
      b.className = "stamp stamp-muted";
      b.innerHTML = `<i class="led"></i>SYNC`;
    }
    if (ev && ev.code === 4401) {
      showAuthGate("Sesi WebSocket tidak terautentikasi. Silakan login.");
      return;
    }
    const delay = Math.min(30000, 1500 * Math.pow(1.6, Math.min(6, state.wsReconnectAttempts++)));
    state.wsReconnectTimer = setTimeout(connectWebSocket, Math.round(delay));
  };
}

function bindEvents() {
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });

  $("btnThemeToggle")?.addEventListener("click", () => {
    const cur = document.documentElement.getAttribute("data-theme") || "dark";
    const next = cur === "light" ? "dark" : "light";
    applyTheme(next, true);
  });

  const tabKeys = {
    "1": "live",
    "2": "portfolio",
    "3": "intelligence",
    "4": "backtest",
    "5": "analytics",
    "6": "models",
    "7": "settings",
  };
  document.addEventListener("keydown", (e) => {
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    if (!$("authGate")?.classList.contains("hidden")) return;
    if (!$("confirmModal")?.classList.contains("hidden")) return;
    const active = document.activeElement;
    const tag = (active?.tagName || "").toLowerCase();
    if (tag === "input" || tag === "select" || tag === "textarea" || active?.isContentEditable) return;
    if (tabKeys[e.key]) {
      switchTab(tabKeys[e.key]);
      return;
    }
    if ((e.key === "[" || e.key === "]") && state.activeTab === "live") {
      const sel = $("chartSymbol");
      if (!sel || sel.options.length < 2) return;
      const delta = e.key === "]" ? 1 : -1;
      const nextIdx = (sel.selectedIndex + delta + sel.options.length) % sel.options.length;
      sel.selectedIndex = nextIdx;
      loadMarketChart();
      loadNews();
    }
  });

  $("positionsBody")?.addEventListener("click", (e) => {
    const beBtn = e.target.closest(".btn-be-pos");
    if (beBtn?.dataset.beSym) {
      lockBreakEvenPosition(beBtn.dataset.beSym);
      return;
    }
    const editBtn = e.target.closest(".btn-edit-pos");
    if (editBtn?.dataset.editSym) {
      openEditPositionModal(editBtn.dataset.editSym);
      return;
    }
    const btn = e.target.closest(".btn-close-pos");
    if (!btn) return;
    const sym = btn.dataset.closeSym;
    const ratio = Number(btn.dataset.closeRatio || 1.0);
    if (sym) closePosition(sym, ratio);
  });

  $("openOrdersBody")?.addEventListener("click", (e) => {
    const btn = e.target.closest(".btn-cancel-open-order");
    if (btn?.dataset.cancelOid) {
      cancelOpenOrder(btn.dataset.cancelOid);
    }
  });

  $("btnAddPriceAlert")?.addEventListener("click", createPriceAlert);
  $("priceAlertsList")?.addEventListener("click", (e) => {
    const del = e.target.closest(".alert-chip-del");
    if (del?.dataset.delAlert) {
      deletePriceAlert(del.dataset.delAlert);
    }
  });

  $("editPosCancel")?.addEventListener("click", closeEditPositionModal);
  $("editPosModal")?.addEventListener("click", (e) => {
    if (e.target === $("editPosModal")) closeEditPositionModal();
  });
  $("btnFillBreakEven")?.addEventListener("click", () => {
    if (!_editingPositionSym) return;
    const pos = (state.summary?.positions || []).find((p) => p.symbol === _editingPositionSym);
    if (!pos) return;
    const entry = Number(pos.entry_price || 0);
    const feeBuf = 0.0022;
    const bePx = String(pos.side || "LONG").toUpperCase() === "SHORT" ? entry * (1 - feeBuf) : entry * (1 + feeBuf);
    if ($("editPosSlInput")) $("editPosSlInput").value = Number(bePx.toFixed(6));
  });
  $("editPosSave")?.addEventListener("click", async () => {
    if (!_editingPositionSym) return;
    const sl = Number($("editPosSlInput")?.value || 0);
    const tp = Number($("editPosTpInput")?.value || 0);
    if (sl <= 0 || tp <= 0) {
      toast("SL dan TP harus lebih dari 0.", "err");
      return;
    }
    try {
      const res = await apiFetch(`/api/positions/${encodeURIComponent(_editingPositionSym)}`, {
        method: "PATCH",
        body: JSON.stringify({ stop_loss: sl, take_profit: tp }),
      });
      closeEditPositionModal();
      if (res.summary) renderSummary(res.summary);
      toast(`SL/TP ${res.symbol} berhasil diperbarui & disinkronkan.`, "ok");
    } catch (err) {
      toast(`Gagal menyimpan SL/TP: ${err.message}`, "err");
    }
  });

  $("obTickGroup")?.addEventListener("change", (e) => {
    state.obTickGroup = Number(e.target.value || 0);
    state.prevObAsks.clear();
    state.prevObBids.clear();
    if (state.latestOrderbook) renderMiniOrderBook(state.latestOrderbook);
  });

  document.querySelectorAll(".ob-subtab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.dataset.obSubtab;
      document.querySelectorAll(".ob-subtab-btn").forEach((b) => b.classList.toggle("active", b === btn));
      $("obTradesPanel")?.classList.toggle("hidden", target !== "trades");
      $("obQuantPanel")?.classList.toggle("hidden", target !== "quant");
    });
  });

  $("miniOrderBookPane")?.addEventListener("click", (e) => {
    const obRow = e.target.closest(".ob-row[data-ob-px]");
    if (obRow) {
      fillManualLimitPrice(obRow.dataset.obPx);
      return;
    }
    const trRow = e.target.closest(".tape-row-trade[data-trade-px]");
    if (trRow) {
      fillManualLimitPrice(trRow.dataset.tradePx);
    }
  });

  $("manualOrderMode")?.addEventListener("change", (e) => {
    const isLim = e.target.value === "LIMIT" || e.target.value === "LIMIT_GTC";
    const inp = $("manualLimitPrice");
    if (inp) {
      inp.classList.toggle("hidden", !isLim);
      if (isLim && !inp.value && state.lastCandle?.close) {
        inp.value = String(state.lastCandle.close);
      }
    }
  });

  ["chkChartEma", "chkChartBb", "chkChartVwap", "chkChartRsi", "chkChartPosLines"].forEach((id) => {
    $(id)?.addEventListener("change", applyChartOverlayVisibility);
  });

  if (!state.barCountdownTimer) {
    state.barCountdownTimer = setInterval(updateChartBarCountdown, 1000);
  }

  document.querySelectorAll(".tf-pill").forEach((btn) => {
    btn.addEventListener("click", () => {
      $("chartTimeframe").value = btn.dataset.tf;
      loadMarketChart();
    });
  });

  document.querySelectorAll(".subtab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const scope = btn.closest(".tab-panel") || document;
      scope.querySelectorAll(".subtab-btn").forEach((b) => b.classList.remove("active"));
      scope.querySelectorAll(".subtab-panel").forEach((p) => p.classList.remove("active"));
      btn.classList.add("active");
      const targetPanel = $(`subtab-${btn.dataset.subtab}`);
      if (targetPanel) targetPanel.classList.add("active");

      if (scope.id === "tab-settings" && $("cfgOpsExtraCards")) {
        $("cfgOpsExtraCards").classList.toggle("hidden", btn.dataset.subtab !== "cfg-ops");
      }

      setTimeout(() => {
        resizeCharts();
        if (btn.dataset.subtab === "pos-equity" && state.charts.paperEq) {
          state.charts.paperEq.timeScale().fitContent();
        }
        if (state.sentinel && state.sentinel.roamEnabled) {
          state.sentinel._collectWaypoints();
        }
      }, 60);
    });
  });

  $("btnStartPause").addEventListener("click", async () => {
    const running = state.summary?.bot_running;
    try {
      const res = await apiFetch(running ? "/api/bot/pause" : "/api/bot/start", { method: "POST" });
      renderSummary(res.summary);
      pushSentinelTape("ENGINE", running ? "Bot dijeda oleh operator." : "Bot aktif — mode PATROL dimulai.", running ? "accent" : "pos");
      toast(running ? "Bot dijeda." : "Bot otomatis aktif.", "ok");
    } catch (err) {
      toast(err.message, "err");
    }
  });

  $("btnCycleNow").addEventListener("click", async () => {
    const btn = $("btnCycleNow");
    state.isScanningCycle = true;
    setPipelineScanningPulse(true);
    if (state.sentinel) {
      state.sentinel.triggerActivity("SCANNING", {
        targetSelector: "#decisionFunnelPane",
      });
      syncSentinelBadge("SCANNING");
    }
    updateSentinelClock();
    try {
      await withButtonLoading(btn, `${ICON.refresh}<span>Scanning...</span>`, async () => {
        const res = await apiFetch("/api/bot/cycle-now", { method: "POST", body: JSON.stringify({}) });
        renderSummary(res.summary);
        flashPipelineResult(res.summary?.quant_telemetry);
        await refreshLiveViews(false);
        toast(`Siklus selesai (${(res.events || []).length} event diproses).`, "ok");
      });
    } catch (err) {
      toast(`Gagal menjalankan siklus: ${err.message}`, "err");
    } finally {
      state.isScanningCycle = false;
      setPipelineScanningPulse(false);
      updateSentinelClock();
    }
  });

  $("btnSentinelRoam")?.addEventListener("click", () => {
    if (!state.sentinel) return;
    const on = state.sentinel.toggleRoam();
    const btn = $("btnSentinelRoam");
    if (btn) {
      btn.textContent = on ? "ROAM: ON" : "ROAM: OFF";
      btn.classList.toggle("text-pos", on);
    }
  });

  $("btnSentinelAudio")?.addEventListener("click", () => {
    if (!window.AegisAudio) return;
    const on = window.AegisAudio.toggle();
    const btn = $("btnSentinelAudio");
    if (btn) {
      btn.textContent = on ? "AUDIO: ON" : "AUDIO: OFF";
      btn.classList.toggle("text-pos", on);
    }
  });

  $("btnKillSwitch").addEventListener("click", async () => {
    const next = !state.summary?.kill_switch;
    try {
      const res = await apiFetch("/api/bot/kill-switch", {
        method: "POST",
        body: JSON.stringify({ enabled: next }),
      });
      renderSummary(res.summary);
      if (window.AegisAudio && next) window.AegisAudio.play("alert");
      pushSentinelTape("SAFETY", next ? "Kill-Switch DIAKTIFKAN." : "Kill-Switch dimatikan.", next ? "neg" : "pos");
      toast(next ? "Emergency Kill-Switch DIAKTIFKAN." : "Kill-Switch dimatikan.", next ? "err" : "ok");
    } catch (err) {
      toast(err.message, "err");
    }
  });

  async function runManualAiValidation(btn) {
    const sym = $("chartSymbol").value;
    if (state.sentinel) {
      state.sentinel.triggerActivity("AI_VALIDATING", { symbol: sym });
      syncSentinelBadge("AI_VALIDATING");
    }
    try {
      await withButtonLoading(btn, `${ICON.crosshair}<span>Menganalisis...</span>`, async () => {
        const res = await apiFetch("/api/ai/analyze", {
          method: "POST",
          body: JSON.stringify({ symbol: sym }),
        });
        await refreshLiveViews(false);
        toast(`${sym}: ${res.validation.decision} (${res.source})`, "ok");
      });
    } catch (err) {
      toast(`Analisis AI gagal: ${err.message}`, "err");
    }
  }

  $("btnAskGemini")?.addEventListener("click", () => runManualAiValidation($("btnAskGemini")));
  $("btnAskGeminiIntel")?.addEventListener("click", () => runManualAiValidation($("btnAskGeminiIntel")));

  $("chartSymbol").addEventListener("change", () => {
    loadMarketChart();
    loadNews();
  });
  $("chartTimeframe").addEventListener("change", loadMarketChart);
  $("btnRefreshChart").addEventListener("click", loadMarketChart);
  $("btnRefreshNews").addEventListener("click", loadNews);
  $("btnRefreshAnalytics").addEventListener("click", loadAnalytics);

  $("backtestForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = $("btnRunBacktest");
    btn.disabled = true;
    btn.innerHTML = `${ICON.refresh}<span>Running Walk-Forward...</span>`;
    btn.classList.add("is-loading");
    try {
      const payload = {
        symbol: $("btSymbol").value,
        timeframe: $("btTimeframe").value,
        bars: Number($("btBars").value),
        initial_capital: Number($("btCapital").value),
        buy_prob_threshold: Number($("btBuyThr").value),
        risk_per_trade_pct: Number($("btRiskPct").value) / 100.0,
        atr_sl_mult: Number($("btSlMult").value),
        atr_tp_mult: Number($("btTpMult").value),
        enable_derivatives: $("btUseDeriv").checked,
        enable_ensemble_xgb: $("btUseXgb").checked,
        enable_regime_switching: $("btUseRegime").checked,
        enable_partial_tp: $("btUsePartialTp").checked,
        allow_short: Boolean($("btAllowShort")?.checked ?? false),
        enable_ev_gate: Boolean($("btUseEvGate")?.checked ?? true),
        enable_kelly_sizing: Boolean($("btUseKelly")?.checked ?? false),
        enable_strategy_crew: Boolean($("btUseCrew")?.checked ?? true),
        enable_bayesian_fusion: Boolean($("btUseBayes")?.checked ?? true),
      };
      const r = await apiFetch("/api/backtest/run", { method: "POST", body: JSON.stringify(payload) });
      $("btResultsWrap").classList.remove("hidden");

      const retEl = $("btReturn");
      retEl.textContent = fmtPct(r.total_return_pct);
      retEl.className = `kpi-value mono ${r.total_return_pct >= 0 ? "text-pos" : "text-neg"}`;
      $("btFinalEq").textContent = `FINAL ${fmtUsd(r.final_equity)}`;

      const bhEl = $("btBenchmark");
      bhEl.textContent = fmtPct(r.buy_and_hold_return_pct);
      bhEl.className = `kpi-value mono ${r.buy_and_hold_return_pct >= 0 ? "text-pos" : "text-neg"}`;
      $("btOosBars").textContent = `${r.oos_bars} OOS BARS`;

      $("btSharpe").textContent = Number(r.sharpe_ratio).toFixed(2);
      $("btSortino").textContent = `SORTINO ${Number(r.sortino_ratio).toFixed(2)}`;
      $("btMaxDd").textContent = `-${Number(r.max_drawdown_pct).toFixed(2)}%`;
      $("btFees").textContent = `FEES ${fmtUsd(r.total_fees)}`;
      $("btWinRate").textContent = `${Number(r.win_rate_pct).toFixed(1)}%`;
      $("btTotalTrades").textContent = `${r.total_trades} TRADES`;
      $("btPf").textContent = Number(r.profit_factor).toFixed(2);
      const m = r.model_metrics || {};
      $("btAuc").textContent = `ENS ${Number(m.oos_roc_auc || 0).toFixed(3)} (L:${Number(m.lgbm_oos_roc_auc || 0).toFixed(2)} X:${Number(m.xgb_oos_roc_auc || 0).toFixed(2)})`;

      const rb = r.regime_breakdown || {};
      const evBlk = r.ev_blocked_count ? ` · EV-BLK:${r.ev_blocked_count}` : "";
      $("btRegimeSummary").textContent = `UP:${rb.TRENDING_UP || 0} DN:${rb.TRENDING_DOWN || 0} SW:${rb.SIDEWAYS || 0} VOL:${rb.HIGH_VOLATILITY || 0}${evBlk}`;

      renderMonteCarloGrid($("btMonteCarloGrid"), r.monte_carlo, $("mcBadge"));

      const stratPts = dedupeTimeSeries(r.equity_curve.map((p) => ({ time: p.time, value: p.equity })));
      const benchPts = dedupeTimeSeries(r.equity_curve.map((p) => ({ time: p.time, value: p.benchmark })));
      state.charts.btEqSeries.setData(stratPts);
      state.charts.btBenchSeries.setData(benchPts);
      setTimeout(() => {
        resizeCharts();
        state.charts.backtest.timeScale().fitContent();
      }, 30);

      const tbody = $("btTradesBody");
      if (!r.trades.length) {
        tbody.innerHTML = `<tr><td colspan="8" class="empty-cell">Tidak ada sinyal entry lolos threshold pada periode OOS ini.</td></tr>`;
      } else {
        tbody.innerHTML = r.trades
          .map((t) => {
            const cls = t.realized_pnl >= 0 ? "text-pos" : "text-neg";
            const tSide = String(t.side || "LONG").toUpperCase();
            const sideStamp = `<span class="stamp ${tSide === "SHORT" ? "stamp-neg" : "stamp-pos"}">${tSide}</span>`;
            return `
              <tr>
                <td class="mono small">${fmtShortTime(t.opened_at)}</td>
                <td class="mono small">${fmtShortTime(t.closed_at)}</td>
                <td>${sideStamp} <span class="stamp stamp-muted">${escapeHtml(t.regime || "--")}</span>${t.strategy_id ? ` <span class="stamp stamp-tech">${escapeHtml(t.strategy_id)}</span>` : ""}</td>
                <td class="mono">${fmtPrice(t.entry_price)} → ${fmtPrice(t.exit_price)}</td>
                <td class="mono num text-muted">${fmtUsd(t.fee)}</td>
                <td class="mono num ${cls}">${t.realized_pnl >= 0 ? "+" : ""}${fmtUsd(t.realized_pnl)}</td>
                <td class="mono num ${cls}">${fmtPct(t.realized_pnl_pct)}</td>
                <td><span class="stamp stamp-muted">${escapeHtml(t.reason)}</span></td>
              </tr>
            `;
          })
          .join("");
      }
      toast(`Backtest ${r.symbol} selesai (${r.total_trades} trades).`, "ok");
    } catch (err) {
      toast(`Backtest gagal: ${err.message}`, "err");
    } finally {
      btn.disabled = false;
      btn.classList.remove("is-loading");
      btn.innerHTML = `${ICON.play}<span>Run Walk-Forward Backtest</span>`;
    }
  });

  $("portfolioForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = $("btnRunPortfolio");
    btn.disabled = true;
    btn.classList.add("is-loading");
    btn.innerHTML = `${ICON.refresh}<span>Running Portfolio...</span>`;
    try {
      const syms = $("pfSymbols").value.split(",").map((s) => s.trim()).filter(Boolean);
      const r = await apiFetch("/api/quant/portfolio-backtest", {
        method: "POST",
        body: JSON.stringify({
          symbols: syms,
          timeframe: $("pfTimeframe").value,
          bars: Number($("pfBars").value),
          initial_capital: Number($("pfCapital").value),
          max_open_positions: Number($("pfMaxOpen").value),
          enable_derivatives: $("pfUseDeriv").checked,
          enable_ensemble_xgb: $("pfUseXgb").checked,
          enable_regime_switching: $("pfUseRegime").checked,
          enable_partial_tp: $("pfUsePartialTp").checked,
          enable_ev_gate: Boolean($("pfUseEvGate")?.checked ?? true),
          enable_kelly_sizing: Boolean($("pfUseKelly")?.checked ?? false),
          enable_strategy_crew: Boolean($("pfUseCrew")?.checked ?? true),
        }),
      });
      $("pfResultsWrap").classList.remove("hidden");

      const retEl = $("pfReturn");
      retEl.textContent = fmtPct(r.total_return_pct);
      retEl.className = `kpi-value mono ${r.total_return_pct >= 0 ? "text-pos" : "text-neg"}`;
      $("pfFinalEq").textContent = `FINAL ${fmtUsd(r.final_equity)}`;

      const bhEl = $("pfBenchmark");
      bhEl.textContent = fmtPct(r.buy_and_hold_return_pct);
      bhEl.className = `kpi-value mono ${r.buy_and_hold_return_pct >= 0 ? "text-pos" : "text-neg"}`;
      $("pfOosBars").textContent = `${r.oos_bars} SYNC OOS BARS`;

      $("pfSharpe").textContent = Number(r.sharpe_ratio).toFixed(2);
      $("pfSortino").textContent = `SORTINO ${Number(r.sortino_ratio).toFixed(2)}`;
      $("pfMaxDd").textContent = `-${Number(r.max_drawdown_pct).toFixed(2)}%`;
      $("pfFees").textContent = `FEES ${fmtUsd(r.total_fees)}`;
      $("pfWinRate").textContent = `${Number(r.win_rate_pct).toFixed(1)}%`;
      $("pfTrades").textContent = `${r.total_trades} TRADES`;
      $("pfFactor").textContent = Number(r.profit_factor).toFixed(2);
      $("pfSlots").textContent = `MAX ${r.max_open_positions} SLOTS`;

      const pPts = dedupeTimeSeries(r.equity_curve.map((p) => ({ time: p.time, value: p.equity })));
      const bPts = dedupeTimeSeries(r.equity_curve.map((p) => ({ time: p.time, value: p.benchmark })));
      state.charts.pfEqSeries.setData(pPts);
      state.charts.pfBenchSeries.setData(bPts);
      setTimeout(() => {
        resizeCharts();
        state.charts.portfolio.timeScale().fitContent();
      }, 30);

      $("pfAssetBody").innerHTML = (r.per_asset || [])
        .map((a) => {
          const cls = a.realized_pnl >= 0 ? "text-pos" : "text-neg";
          return `
            <tr>
              <td><strong class="mono">${escapeHtml(a.symbol)}</strong></td>
              <td class="mono num">${a.trades}</td>
              <td class="mono num">${Number(a.win_rate_pct).toFixed(1)}%</td>
              <td class="mono num ${cls}">${a.realized_pnl >= 0 ? "+" : ""}${fmtUsd(a.realized_pnl)}</td>
              <td class="mono num">${Number(a.oos_roc_auc).toFixed(3)}</td>
            </tr>
          `;
        })
        .join("");

      const corr = r.correlation_matrix || {};
      const cols = Object.keys(corr);
      if (!cols.length) {
        $("pfCorrWrap").innerHTML = `<div class="empty-box">Data korelasi tidak tersedia.</div>`;
      } else {
        $("pfCorrWrap").innerHTML = `
          <table class="data-table">
            <thead><tr><th>ASET</th>${cols.map((c) => `<th style="text-align:center;">${escapeHtml(c)}</th>`).join("")}</tr></thead>
            <tbody>
              ${cols
                .map(
                  (rSym) => `
                  <tr>
                    <td><strong class="mono">${escapeHtml(rSym)}</strong></td>
                    ${cols
                      .map((cSym) => {
                        const val = Number(corr[rSym][cSym]);
                        const hCls =
                          val >= 0.75 ? "corr-high" : val >= 0.4 ? "corr-mid" : val < 0 ? "corr-neg" : "corr-low";
                        return `<td class="mono corr-cell ${hCls}">${val.toFixed(2)}</td>`;
                      })
                      .join("")}
                  </tr>
                `
                )
                .join("")}
            </tbody>
          </table>
        `;
      }

      renderMonteCarloGrid($("pfMonteCarloGrid"), r.monte_carlo);
      toast(`Portfolio Backtest (${(r.symbols || []).length} aset) selesai.`, "ok");
    } catch (err) {
      toast(`Portfolio Backtest gagal: ${err.message}`, "err");
    } finally {
      btn.disabled = false;
      btn.classList.remove("is-loading");
      btn.innerHTML = `${ICON.play}<span>Run Portfolio Backtest</span>`;
    }
  });

  $("optimizerForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = $("btnRunOptimizer");
    btn.disabled = true;
    btn.classList.add("is-loading");
    btn.innerHTML = `${ICON.refresh}<span>Testing 36 Combos...</span>`;
    try {
      const r = await apiFetch("/api/quant/optimize", {
        method: "POST",
        body: JSON.stringify({
          symbol: $("optSymbol").value,
          timeframe: $("optTimeframe").value,
          bars: Number($("optBars").value),
          initial_capital: Number($("optCapital").value),
        }),
      });
      state.lastOptimizerBest = r.best_params;
      $("optResultsWrap").classList.remove("hidden");

      const warnBanner = $("optWarningBanner");
      const genBadge = $("optGenBadge");
      if (r.generalization_warning) {
        warnBanner.classList.remove("hidden");
        genBadge.className = "stamp stamp-neg";
        genBadge.textContent = "OVERFIT RISK";
      } else {
        warnBanner.classList.add("hidden");
        genBadge.className = "stamp stamp-pos";
        genBadge.textContent = "GENERALIZATION OK";
      }

      const bp = r.best_params;
      $("optBestParamsBox").innerHTML = `
        <div class="mc-item"><span>Buy Threshold</span><strong class="mono">${bp.buy_prob_threshold}</strong></div>
        <div class="mc-item"><span>ATR SL Mult</span><strong class="mono">${bp.atr_sl_mult}x</strong></div>
        <div class="mc-item"><span>ATR TP2 Mult</span><strong class="mono">${bp.atr_tp_mult}x</strong></div>
        <div class="mc-item"><span>Partial TP1</span><strong class="mono">${bp.enable_partial_tp ? "ON (50% + BE)" : "OFF"}</strong></div>
      `;

      const opt = r.opt_metrics || {};
      const hold = r.holdout_metrics || {};
      $("optHoldoutCompare").innerHTML = `
        <div class="mc-item"><span>Opt (65%) Return</span><strong class="mono ${opt.return_pct >= 0 ? "text-pos" : "text-neg"}">${fmtPct(opt.return_pct)}</strong></div>
        <div class="mc-item"><span>Opt Sharpe / DD</span><strong class="mono">${opt.sharpe_ratio} / -${opt.max_drawdown_pct}%</strong></div>
        <div class="mc-item"><span>Holdout (35%) Return</span><strong class="mono ${hold.return_pct >= 0 ? "text-pos" : "text-neg"}">${fmtPct(hold.return_pct)}</strong></div>
        <div class="mc-item"><span>Holdout Sharpe / DD</span><strong class="mono">${hold.sharpe_ratio} / -${hold.max_drawdown_pct}%</strong></div>
      `;

      $("optTrialsBody").innerHTML = (r.top_trials || [])
        .map((t, idx) => {
          const cls = t.return_pct >= 0 ? "text-pos" : "text-neg";
          return `
            <tr>
              <td class="mono">${idx + 1}</td>
              <td class="mono num">${t.buy_prob_threshold}</td>
              <td class="mono num">${t.atr_sl_mult}</td>
              <td class="mono num">${t.atr_tp_mult}</td>
              <td class="mono">${t.enable_partial_tp ? "ON" : "OFF"}</td>
              <td class="mono num"><strong>${t.score}</strong></td>
              <td class="mono num ${cls}">${fmtPct(t.return_pct)}</td>
              <td class="mono num">${t.sharpe_ratio}</td>
              <td class="mono num text-neg">-${t.max_drawdown_pct}%</td>
              <td class="mono num">${t.win_rate_pct}%</td>
              <td class="mono num">${t.total_trades}</td>
            </tr>
          `;
        })
        .join("");

      toast(`Optimizer ${r.symbol} selesai (${r.combinations_tested} kombinasi).`, "ok");
    } catch (err) {
      toast(`Optimizer gagal: ${err.message}`, "err");
    } finally {
      btn.disabled = false;
      btn.classList.remove("is-loading");
      btn.innerHTML = `${ICON.compass}<span>Run Parameter Optimizer</span>`;
    }
  });

  $("btnApplyBestParams").addEventListener("click", async () => {
    if (!state.lastOptimizerBest) return;
    try {
      const updated = await apiFetch("/api/settings", {
        method: "PUT",
        body: JSON.stringify(state.lastOptimizerBest),
      });
      populateSettingsForm(updated);
      toast("Parameter terbaik berhasil diterapkan ke konfigurasi bot.", "ok");
    } catch (err) {
      toast(`Gagal menerapkan parameter: ${err.message}`, "err");
    }
  });

  $("trainForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = $("btnTrainModel");
    btn.disabled = true;
    btn.classList.add("is-loading");
    btn.innerHTML = `${ICON.refresh}<span>Training Ensemble...</span>`;
    try {
      const res = await apiFetch("/api/ml/train", {
        method: "POST",
        body: JSON.stringify({
          symbol: $("trSymbol").value,
          timeframe: $("trTimeframe").value,
          bars: Number($("trBars").value),
        }),
      });
      toast(`Ensemble ${res.symbol} terlatih (OOS AUC: ${res.metrics.oos_roc_auc}).`, "ok");
      await loadModelsAndDrift();
    } catch (err) {
      toast(`Training gagal: ${err.message}`, "err");
    } finally {
      btn.disabled = false;
      btn.classList.remove("is-loading");
      btn.innerHTML = `${ICON.bolt}<span>Train Ensemble Model</span>`;
    }
  });

  $("btnRetrainAll").addEventListener("click", async () => {
    const btn = $("btnRetrainAll");
    btn.disabled = true;
    btn.classList.add("is-loading");
    btn.innerHTML = `${ICON.refresh}<span>Retraining...</span>`;
    try {
      const res = await apiFetch("/api/ml/retrain-all", { method: "POST" });
      toast(`Selesai melatih ulang ${(res.retrained || []).length} model watchlist.`, "ok");
      await loadModelsAndDrift();
    } catch (err) {
      toast(`Retrain gagal: ${err.message}`, "err");
    } finally {
      btn.disabled = false;
      btn.classList.remove("is-loading");
      btn.innerHTML = `${ICON.refresh}<span>Retrain All Watchlist</span>`;
    }
  });

  $("btnTestTestnet").addEventListener("click", async () => {
    const out = $("testnetCheckResult");
    out.textContent = "TESTING CONNECTION...";
    try {
      const res = await apiFetch("/api/broker/testnet/status");
      if (res.connected) {
        const assets = Object.entries(res.balances || {})
          .slice(0, 4)
          .map(([k, v]) => `${k}:${v.free}`)
          .join(" · ");
        out.textContent = `CONNECTED (${res.exchange.toUpperCase()} SANDBOX) ${assets}`;
        out.className = "small mono text-pos";
        toast(`Testnet ${res.exchange.toUpperCase()} terhubung.`, "ok");
      } else {
        out.textContent = `${res.error || "Gagal terhubung"}`;
        out.className = "small mono text-neg";
        toast(`Testnet gagal: ${res.error}`, "err");
      }
    } catch (err) {
      out.textContent = `${err.message}`;
      out.className = "small mono text-neg";
    }
  });

  $("btnTestAlert").addEventListener("click", async () => {
    try {
      const res = await apiFetch("/api/notifications/test", { method: "POST" });
      const tg = res.telegram?.sent ? "TG:OK" : `TG:${res.telegram?.detail}`;
      const dc = res.discord?.sent ? "DC:OK" : `DC:${res.discord?.detail}`;
      toast(`Test Alert -> ${tg} | ${dc}`, res.telegram?.sent || res.discord?.sent ? "ok" : "info");
    } catch (err) {
      toast(`Test alert gagal: ${err.message}`, "err");
    }
  });

  $("btnSendDaily").addEventListener("click", async () => {
    try {
      const res = await apiFetch("/api/notifications/daily-summary", { method: "POST" });
      toast(
        res.telegram?.sent || res.discord?.sent
          ? "Ringkasan harian terkirim."
          : "Konfigurasikan Telegram/Discord terlebih dahulu lalu klik Simpan.",
        res.telegram?.sent || res.discord?.sent ? "ok" : "info"
      );
    } catch (err) {
      toast(err.message, "err");
    }
  });

  $("btnReconcile")?.addEventListener("click", async () => {
    const out = $("testnetCheckResult");
    if (out) out.textContent = "RECONCILING EXCHANGE...";
    try {
      const rep = await apiFetch("/api/broker/reconcile", { method: "POST" });
      if (rep.synced) {
        if (out) {
          out.textContent = `SYNCED (${rep.mode} · FREE $${rep.exchange_usdt_free})`;
          out.className = "small mono text-pos";
        }
        toast(`Rekonsiliasi selesai (${rep.mode}): sinkron.`, "ok");
      } else {
        const msg = (rep.discrepancies || []).join(" | ") || rep.error || "Perlu perhatian";
        if (out) {
          out.textContent = msg;
          out.className = "small mono text-neg";
        }
        toast(`Rekonsiliasi menemukan selisih: ${msg}`, "err");
      }
      await loadOpsHealth();
    } catch (err) {
      if (out) {
        out.textContent = err.message;
        out.className = "small mono text-neg";
      }
      toast(`Rekonsiliasi gagal: ${err.message}`, "err");
    }
  });

  $("btnBackupNow")?.addEventListener("click", async () => {
    try {
      const res = await apiFetch("/api/ops/backup", { method: "POST" });
      toast(`Backup SQLite dibuat: ${res.filename} (${res.size_kb} KB).`, "ok");
      await loadOpsHealth();
    } catch (err) {
      toast(`Backup gagal: ${err.message}`, "err");
    }
  });

  $("btnRefreshOps")?.addEventListener("click", loadOpsHealth);
  $("btnRefreshCorr")?.addEventListener("click", () => loadQuantTelemetry(true));
  $("btnMotionToggle")?.addEventListener("click", () => {
    const currentlyReduced = document.documentElement.getAttribute("data-motion") === "reduced";
    applyMotionPreference(!currentlyReduced, true);
    toast(currentlyReduced ? "Animasi telemetri diaktifkan." : "Mode hemat gerak (Reduced Motion) diaktifkan.", "info");
  });

  $("btnRefreshAiStatus")?.addEventListener("click", async () => {
    try {
      const st = await apiFetch("/api/ai/providers");
      renderAiChainStamps(st, state.settings);
      toast(`AI Router aktif: ${st.active_display}`, "ok");
    } catch (err) {
      toast(`Gagal memuat status kuota AI: ${err.message}`, "err");
    }
  });

  $("btnProbeAiProviders")?.addEventListener("click", async () => {
    const btn = $("btnProbeAiProviders");
    try {
      await withButtonLoading(btn, `<span>Menguji AI...</span>`, async () => {
        const rep = await apiFetch("/api/ai/probe", { method: "POST" });
        renderAiProbeReport(rep);
        if (rep.providers_status) {
          renderAiChainStamps(rep.providers_status, state.settings);
          if ($("setAiProviderOrder") && rep.runtime_order) {
            $("setAiProviderOrder").value = rep.runtime_order.join(",");
          }
        }
        toast(`Probe selesai · Urutan sehat: ${(rep.runtime_order || []).join(" -> ")}`, "ok");
      });
    } catch (err) {
      toast(`Probe AI gagal: ${err.message}`, "err");
    }
  });

  $("aiProbeReportBox")?.addEventListener("click", async (e) => {
    const btn = e.target.closest(".btn-apply-ai-model");
    if (!btn) return;
    const prov = btn.dataset.aiProv;
    const mdl = btn.dataset.aiModel;
    if (!prov || !mdl) return;
    const body = prov === "groq" ? { groq_model: mdl } : prov === "openrouter" ? { openrouter_model: mdl } : null;
    if (!body) return;
    if (prov === "groq" && $("setGroqModel")) $("setGroqModel").value = mdl;
    if (prov === "openrouter" && $("setOpenRouterModel")) $("setOpenRouterModel").value = mdl;
    try {
      await apiFetch("/api/settings", { method: "PUT", body: JSON.stringify(body) });
      toast(`Model ${prov.toUpperCase()} diperbarui ke ${mdl}. Jalankan probe lagi untuk konfirmasi!`, "ok");
    } catch (err) {
      toast(`Gagal menyimpan model rekomendasi: ${err.message}`, "err");
    }
  });

  $("btnPreset2Way")?.addEventListener("click", () => {
    if ($("setExecMode")) $("setExecMode").value = "EXCHANGE_TESTNET";
    if ($("setMarketType")) $("setMarketType").value = "futures";
    if ($("setFuturesLev")) $("setFuturesLev").value = 2;
    if ($("setEnableShort")) $("setEnableShort").checked = true;
    if ($("setOrderType")) $("setOrderType").value = "SMART_MAKER";
    syncSettingsToggleDependencies();
    markSettingsDirty(true);
    toast("Preset 2-Way Futures (2x · LONG+SHORT · SMART_MAKER) diisi. Pastikan saldo USDT Futures Testnet tersedia lalu klik Save.", "info");
  });

  function applyMicroCapitalPreset() {
    if ($("setMarketType")) $("setMarketType").value = "futures";
    if ($("setFuturesLev")) $("setFuturesLev").value = 2;
    if ($("setEnableShort")) $("setEnableShort").checked = true;
    if ($("setOrderType")) $("setOrderType").value = "SMART_MAKER";
    if ($("setNativeSlTp")) $("setNativeSlTp").checked = true;
    if ($("setUserDataWs")) $("setUserDataWs").checked = true;

    if ($("setWatchlist")) $("setWatchlist").value = "SUI/USDT,ADA/USDT,BNB/USDT";
    if ($("setTimeframe")) $("setTimeframe").value = "1h";
    if ($("setAutoScanner")) $("setAutoScanner").checked = false;
    if ($("setModelQualityGate")) $("setModelQualityGate").checked = true;
    if ($("setHistoryBars")) $("setHistoryBars").value = 4500;

    if ($("setRiskPct")) $("setRiskPct").value = "2.00";
    if ($("setMaxPosPct")) $("setMaxPosPct").value = "38.0";
    if ($("setMaxOpen")) $("setMaxOpen").value = 2;
    if ($("setAtrSl")) $("setAtrSl").value = "1.8";
    if ($("setAtrTp")) $("setAtrTp").value = "3.0";
    if ($("setEnablePartialTp")) $("setEnablePartialTp").checked = false;
    if ($("setBeOnTp1")) $("setBeOnTp1").checked = false;
    if ($("setDailyLoss")) $("setDailyLoss").value = "4.0";
    if ($("setMaxDd")) $("setMaxDd").value = "12.0";
    if ($("setMaxConsecLoss")) $("setMaxConsecLoss").value = 3;
    if ($("setLossCooldown")) $("setLossCooldown").value = 120;
    if ($("setCorrGuard")) $("setCorrGuard").checked = true;
    if ($("setMaxHeat")) $("setMaxHeat").value = "5.0";

    if ($("setEnableEvGate")) $("setEnableEvGate").checked = true;
    if ($("setMinEvEdgePct")) $("setMinEvEdgePct").value = "0.08";
    if ($("setEnableKelly")) $("setEnableKelly").checked = false;
    if ($("setEnableVetting")) $("setEnableVetting").checked = true;
    if ($("setMacroGuard")) $("setMacroGuard").checked = true;

    syncSettingsToggleDependencies();
    markSettingsDirty(true);
    toast(
      "Preset Modal Mikro ($30–$50) diisi: Futures 2x, SUI/ADA/BNB, 1h, Risiko 2%, Maks 38%/koin, SL 1.8x / TP 3.0x, Quality Gate ON, Partial TP1 OFF. Klik 'Simpan Semua Pengaturan' untuk menerapkan.",
      "info"
    );
  }

  $("btnPresetMicroCapital")?.addEventListener("click", applyMicroCapitalPreset);
  $("btnPresetMicroCapitalRisk")?.addEventListener("click", applyMicroCapitalPreset);

  async function runScannerAction(applyWatchlist) {
    const btn = applyWatchlist ? $("btnApplyScanner") : $("btnRunScanner");
    if (btn) btn.disabled = true;
    try {
      const topN = Number($("setScannerTopN")?.value || 4);
      const minVolUsd = Number($("setScannerMinVol")?.value || 25) * 1000000;
      const res = await apiFetch("/api/scanner/run", {
        method: "POST",
        body: JSON.stringify({
          top_n: topN,
          min_volume_usd: minVolUsd,
          apply_watchlist: Boolean(applyWatchlist),
        }),
      });
      renderScannerResults(res);
      if (applyWatchlist && res.applied_watchlist) {
        if ($("setWatchlist")) $("setWatchlist").value = res.applied_watchlist.join(",");
        hydrateWatchlistQuotes(res.applied_watchlist);
        await loadAllLiveData(false);
        toast(`Watchlist diperbarui (${res.applied_watchlist.join(", ")}).`, "ok");
      } else {
        toast(`Scanner menemukan ${res.qualified_count} pair lolos likuiditas.`, "ok");
      }
    } catch (err) {
      toast(`Scanner gagal: ${err.message}`, "err");
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  $("btnRunScanner")?.addEventListener("click", () => runScannerAction(false));
  $("btnApplyScanner")?.addEventListener("click", () => runScannerAction(true));

  document.querySelectorAll("#watchlistPresetStrip .preset-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const preset = btn.dataset.preset || "";
      if (preset && $("setWatchlist")) {
        $("setWatchlist").value = preset;
        markSettingsDirty(true);
        toast(`Preset "${btn.textContent.trim()}" diisi ke Watchlist. Klik Save All Settings untuk menerapkan.`, "info");
      }
    });
  });

  document.querySelectorAll("#pfPresetStrip .preset-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const preset = btn.dataset.pfPreset || "";
      if (preset && $("pfSymbols")) {
        $("pfSymbols").value = preset;
        toast(`Preset portofolio "${btn.textContent.trim()}" diisi. Klik Jalankan Portfolio Backtest.`, "info");
      }
    });
  });

  $("btnSyncExchangeCapital")?.addEventListener("click", async () => {
    const btn = $("btnSyncExchangeCapital");
    try {
      await withButtonLoading(btn, `<span>Syncing...</span>`, async () => {
        const res = await apiFetch("/api/broker/sync-capital", { method: "POST" });
        if (res.summary) renderSummary(res.summary);
        toast(`Saldo lokal disinkronkan dengan Bursa (USDT Total ${fmtUsd(res.usdt_total)}).`, "ok");
      });
    } catch (err) {
      toast(`Sync saldo bursa gagal: ${err.message}`, "err");
    }
  });

  async function runManualTicket(dryRun) {
    const sym = $("chartSymbol")?.value || state.selectedSymbol || "BTC/USDT";
    const side = $("manualSideSelect")?.value || "LONG";
    const orderMode = $("manualOrderMode")?.value || "AUTO";
    const rawLimit = $("manualLimitPrice")?.value;
    const isLimMode = orderMode === "LIMIT" || orderMode === "LIMIT_GTC";
    const limitPrice = isLimMode && rawLimit ? Number(rawLimit) : null;
    const sizeMult = Number($("manualSizeSelect")?.value || 1.0);
    const out = $("manualTicketPreview");
    const btn = dryRun ? $("btnManualPreview") : $("btnManualOpen");

    if (isLimMode && (!limitPrice || !Number.isFinite(limitPrice) || limitPrice <= 0)) {
      toast("Masukkan Harga Limit > 0 (atau klik salah satu harga Order Book).", "err");
      return;
    }

    if (!dryRun) {
      const ok = await openConfirmModal(
        `Open Posisi Manual ${side} ${sym}?`,
        `Order ${side} (${orderMode}${limitPrice ? ` @ ${limitPrice}` : ""}) pada ${sym} (${Math.round(sizeMult * 100)}% skala porsi risiko) akan dieksekusi dengan SL, TP1, & TP2 otomatis dari RiskManager.`
      );
      if (!ok) return;
    }

    try {
      await withButtonLoading(btn, dryRun ? `<span>Simulasi...</span>` : `<span>Opening...</span>`, async () => {
        const res = await apiFetch("/api/positions/open", {
          method: "POST",
          body: JSON.stringify({
            symbol: sym,
            side,
            size_multiplier: sizeMult,
            dry_run: Boolean(dryRun),
            note: "Dashboard Manual Ticket",
            order_mode: orderMode,
            limit_price: limitPrice,
          }),
        });
        const cur = res.quote_currency || "USD";
        const liqTxt = Number(res.liquidation_price || 0) > 0 ? ` · Liq <span class="text-neg">${fmtPrice(res.liquidation_price, cur)}</span>` : "";
        const modeTxt = res.order_mode && res.order_mode !== "AUTO" ? ` · ${escapeHtml(res.order_mode)}` : "";
        const summaryHtml = `${escapeHtml(res.symbol)} <strong>${escapeHtml(res.side)}</strong> (${escapeHtml(res.broker_mode)}${modeTxt}) · Qty <strong>${Number(res.qty).toFixed(4)}</strong> @ ${fmtPrice(res.entry_price, cur)} · SL <span class="text-neg">${fmtPrice(res.stop_loss, cur)}</span> · TP1 ${fmtPrice(res.tp1_price, cur)} · TP2 <span class="text-pos">${fmtPrice(res.take_profit, cur)}</span>${liqTxt} · Margin ${fmtUsd(res.margin_required_usd)} · Max Risk ${fmtUsd(res.risk_amount_usd)}`;
        if (out) {
          const badgeHtml = dryRun
            ? `<span class="stamp stamp-tech">PREVIEW</span> `
            : res.resting && res.order_status === "OPEN"
            ? `<span class="stamp stamp-tech">LIMIT GTC OPEN</span> `
            : `<span class="stamp stamp-pos">OPENED</span> `;
          out.innerHTML = badgeHtml + summaryHtml;
        }
        if (!dryRun) {
          if (res.summary) renderSummary(res.summary);
          await refreshLiveViews(false);
          toast(
            res.resting && res.order_status === "OPEN"
              ? `Order Limit GTC ${res.side} ${res.symbol} @ ${res.entry_price} menunggu fill.`
              : `Posisi manual ${res.side} ${res.symbol} berhasil dibuka.`,
            "ok"
          );
        }
      });
    } catch (err) {
      if (out) out.innerHTML = `<span class="text-neg">${escapeHtml(err.message)}</span>`;
      toast(`Manual ticket gagal: ${err.message}`, "err");
    }
  }

  $("btnManualPreview")?.addEventListener("click", () => runManualTicket(true));
  $("btnManualOpen")?.addEventListener("click", () => runManualTicket(false));

  $("passwordForm")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = $("btnChangePassword");
    const cur = $("setCurPassword")?.value || "";
    const next = $("setNewPassword")?.value || "";
    const out = $("pwdChangeResult");
    if (!cur || next.length < 6) {
      if (out) {
        out.textContent = "Isi password lama & password baru (min 6 karakter).";
        out.className = "small mono text-neg";
      }
      return;
    }
    try {
      await withButtonLoading(btn, `<span>Updating...</span>`, async () => {
        const res = await apiFetch("/api/auth/password", {
          method: "PUT",
          body: JSON.stringify({ current_password: cur, new_password: next }),
        });
        $("setCurPassword").value = "";
        $("setNewPassword").value = "";
        if (out) {
          out.textContent = res.message || "Password diperbarui.";
          out.className = "small mono text-pos";
        }
        toast("Password operator berhasil diperbarui.", "ok");
      });
    } catch (err) {
      if (out) {
        out.textContent = err.message;
        out.className = "small mono text-neg";
      }
      toast(`Gagal ubah password: ${err.message}`, "err");
    }
  });

  $("btnLogout")?.addEventListener("click", async () => {
    try {
      await fetch("/api/auth/logout", { method: "POST", credentials: "same-origin" });
    } catch {
      // ignore
    }
    showAuthGate("");
    toast("Anda telah logout dari terminal.", "info");
  });

  $("loginForm")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = $("btnLoginSubmit");
    const errEl = $("loginError");
    if (errEl) errEl.classList.add("hidden");
    btn.disabled = true;
    try {
      const res = await apiFetch("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({
          username: $("loginUsername").value.trim(),
          password: $("loginPassword").value,
        }),
      });
      $("loginPassword").value = "";
      hideAuthGate(res.username, true);
      await startAuthenticatedApp();
      toast(`Login berhasil sebagai ${res.username}.`, "ok");
    } catch (err) {
      if (errEl) {
        errEl.textContent = err.message || "Login gagal.";
        errEl.classList.remove("hidden");
      }
    } finally {
      btn.disabled = false;
    }
  });

  $("settingsForm")?.addEventListener("input", () => markSettingsDirty(true));
  $("settingsForm")?.addEventListener("change", () => {
    syncSettingsToggleDependencies();
    markSettingsDirty(true);
  });

  $("settingsForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const payload = {
      gemini_model: $("setGeminiModel").value,
      enable_google_search: $("setGoogleSearch").checked,
      validation_cooldown_sec: Number($("setCooldown").value),
      ai_routing_strategy: $("setAiStrategy")?.value || "failover",
      ai_provider_order: ($("setAiProviderOrder")?.value || "gemini,groq,openrouter,deepseek,anthropic,openai")
        .split(",")
        .map((s) => s.trim().toLowerCase())
        .filter(Boolean),
      groq_model: $("setGroqModel")?.value.trim() || "llama-3.3-70b-versatile",
      openrouter_model: $("setOpenRouterModel")?.value.trim() || "deepseek/deepseek-chat-v3-0324:free",
      deepseek_model: $("setDeepseekModel")?.value.trim() || "deepseek-chat",
      anthropic_model: $("setAnthropicModel")?.value.trim() || "claude-3-5-haiku-latest",
      openai_model: $("setOpenAiModel")?.value.trim() || "gpt-4o-mini",
      openai_base_url: $("setOpenAiBaseUrl")?.value.trim() || "https://api.openai.com/v1",
      labeling_mode: $("setLabelingMode")?.value || "triple_barrier",
      enable_alpha_features: Boolean($("setAlphaFeatures")?.checked ?? true),
      enable_prob_calibration: Boolean($("setProbCalib")?.checked ?? true),
      enable_derivatives_features: $("setEnableDeriv").checked,
      enable_ensemble_xgb: $("setEnableXgb").checked,
      enable_regime_switching: $("setEnableRegime").checked,
      auto_retrain_enabled: $("setAutoRetrain").checked,
      enable_model_quality_gate: Boolean($("setModelQualityGate")?.checked ?? true),
      history_bars: Number($("setHistoryBars")?.value || 3000),
      min_model_oos_auc: Number($("setMinModelAuc")?.value || 0.51),
      max_model_brier_score: Number($("setMaxModelBrier")?.value || 0.26),
      lgbm_weight: Number($("setLgbmWeight").value),
      retrain_interval_days: Number($("setRetrainDays").value),
      drift_accuracy_drop_pct: Number($("setDriftDrop").value) / 100.0,
      execution_mode: $("setExecMode").value,
      market_type: $("setMarketType")?.value || "spot",
      futures_leverage: Number($("setFuturesLev")?.value || 1),
      enable_short_selling: Boolean($("setEnableShort")?.checked ?? false),
      testnet_exchange: $("setTestnetExchange").value,
      order_type: $("setOrderType")?.value || "MARKET",
      max_spread_pct: Number($("setMaxSpread")?.value || 0.35) / 100.0,
      enable_exchange_native_sl_tp: Boolean($("setNativeSlTp")?.checked ?? true),
      enable_user_data_ws: Boolean($("setUserDataWs")?.checked ?? true),
      enable_ws_market_stream: Boolean($("setWsStream")?.checked ?? true),
      auto_backup_enabled: Boolean($("setAutoBackup")?.checked ?? true),
      telegram_chat_id: $("setTgChat").value.trim(),
      enable_telegram_commands: Boolean($("setTgCommands")?.checked ?? true),
      notify_on_trade: $("setNotifyTrade").checked,
      notify_on_veto: $("setNotifyVeto").checked,
      notify_on_risk_alert: $("setNotifyRisk").checked,
      notify_daily_summary: $("setNotifyDaily").checked,
      exchange_id: $("setExchange").value,
      watchlist: $("setWatchlist").value.split(",").map((s) => s.trim()).filter(Boolean),
      timeframe: $("setTimeframe").value,
      poll_interval_seconds: Number($("setPollInterval").value),
      buy_prob_threshold: Number($("setBuyThr").value),
      sell_prob_threshold: Number($("setSellThr").value),
      enable_auto_scanner: Boolean($("setAutoScanner")?.checked ?? false),
      scanner_top_n: Number($("setScannerTopN")?.value || 4),
      scanner_min_volume_usd: Number($("setScannerMinVol")?.value || 25) * 1000000,
      risk_per_trade_pct: Number($("setRiskPct").value) / 100.0,
      max_position_pct: Number($("setMaxPosPct").value) / 100.0,
      max_open_positions: Number($("setMaxOpen").value),
      atr_sl_mult: Number($("setAtrSl").value),
      atr_tp_mult: Number($("setAtrTp").value),
      enable_partial_tp: $("setEnablePartialTp").checked,
      move_sl_to_breakeven_on_tp1: $("setBeOnTp1").checked,
      partial_tp_ratio: Number($("setPartialTpRatio").value) / 100.0,
      atr_tp1_mult: Number($("setAtrTp1").value),
      max_daily_loss_pct: Number($("setDailyLoss").value) / 100.0,
      max_total_drawdown_pct: Number($("setMaxDd").value) / 100.0,
      max_data_staleness_sec: Number($("setStaleSec")?.value || 300),
      max_consecutive_losses: Number($("setMaxConsecLoss")?.value || 3),
      loss_cooldown_minutes: Number($("setLossCooldown")?.value || 120),
      enable_correlation_guard: Boolean($("setCorrGuard")?.checked ?? true),
      max_pair_correlation: Number($("setMaxCorr")?.value || 0.85),
      max_portfolio_heat_pct: Number($("setMaxHeat")?.value || 6.0) / 100.0,
      enable_bayesian_fusion: Boolean($("setBayesianFusion")?.checked ?? true),
      enable_strategy_crew: Boolean($("setStrategyCrew")?.checked ?? true),
      enable_ev_gate: Boolean($("setEnableEvGate")?.checked ?? true),
      min_ev_edge_pct: Number($("setMinEvEdgePct")?.value ?? 0.05) / 100.0,
      enable_kelly_sizing: Boolean($("setEnableKelly")?.checked ?? false),
      kelly_fraction: Number($("setKellyFraction")?.value || 0.25),
      enable_microstructure_vetting: Boolean($("setEnableVetting")?.checked ?? true),
      vetting_min_depth_usd: Number($("setVettingMinDepth")?.value || 25000),
      vetting_max_abs_funding: Number($("setVettingMaxFunding")?.value || 0.15) / 100.0,
      whipsaw_sl_limit: Number($("setWhipsawLimit")?.value || 2),
      whipsaw_cooldown_minutes: Number($("setWhipsawCooldown")?.value || 90),
      enable_macro_calendar_guard: Boolean($("setMacroGuard")?.checked ?? true),
      macro_blackout_minutes: Number($("setMacroBlackoutMin")?.value || 30),
    };
    const rawGem = $("setApiKey").value.trim();
    if (rawGem) payload.gemini_api_key = rawGem;
    const rawGroq = $("setGroqKey")?.value.trim() || "";
    if (rawGroq) payload.groq_api_key = rawGroq;
    const rawOr = $("setOpenRouterKey")?.value.trim() || "";
    if (rawOr) payload.openrouter_api_key = rawOr;
    const rawDs = $("setDeepseekKey")?.value.trim() || "";
    if (rawDs) payload.deepseek_api_key = rawDs;
    const rawAnt = $("setAnthropicKey")?.value.trim() || "";
    if (rawAnt) payload.anthropic_api_key = rawAnt;
    const rawOai = $("setOpenAiKey")?.value.trim() || "";
    if (rawOai) payload.openai_api_key = rawOai;
    const rawTnKey = $("setTestnetKey").value.trim();
    if (rawTnKey) payload.testnet_api_key = rawTnKey;
    const rawTnSec = $("setTestnetSecret").value.trim();
    if (rawTnSec) payload.testnet_api_secret = rawTnSec;
    const rawTgTok = $("setTgToken").value.trim();
    if (rawTgTok) payload.telegram_bot_token = rawTgTok;
    const rawDcUrl = $("setDiscordUrl").value.trim();
    if (rawDcUrl) payload.discord_webhook_url = rawDcUrl;

    const saveBtn = $("btnSaveSettings");
    try {
      await withButtonLoading(saveBtn, `<span>Saving...</span>`, async () => {
        const updated = await apiFetch("/api/settings", {
          method: "PUT",
          body: JSON.stringify(payload),
        });
        populateSettingsForm(updated);
        await refreshLiveViews(false);
        hydrateWatchlistQuotes(updated.watchlist || []);
        toast("Seluruh pengaturan berhasil disimpan.", "ok");
      });
    } catch (err) {
      toast(`Gagal menyimpan pengaturan: ${err.message}`, "err");
    }
  });

  $("btnResetAccount").addEventListener("click", async () => {
    const cap = Number($("resetCapitalInput").value || 10000);
    const confirmed = await openConfirmModal(
      "Reset Akun Paper Trading?",
      `Seluruh posisi virtual lokal, riwayat transaksi, kurva ekuitas, outcome prediksi, dan log AI akan dihapus lalu dimulai ulang dengan modal $${cap.toLocaleString("en-US")}.`
    );
    if (!confirmed) return;
    try {
      const res = await apiFetch("/api/bot/reset", {
        method: "POST",
        body: JSON.stringify({ initial_capital: cap }),
      });
      renderSummary(res.summary);
      await loadAllLiveData(false);
      toast("Akun paper trading berhasil di-reset.", "ok");
    } catch (err) {
      toast(`Reset gagal: ${err.message}`, "err");
    }
  });
}

let appHydrated = false;

async function startAuthenticatedApp() {
  if (!state.charts.main) {
    initCharts();
  }
  if (!state.sentinel && typeof window.OctaviqSentinel === "function" && $("sentinelRoamCanvas")) {
    state.sentinel = new window.OctaviqSentinel($("sentinelRoamCanvas"), {
      onInspectChange: (label) => {
        if ($("sentinelTargetSym")) {
          $("sentinelTargetSym").textContent = label;
        }
      },
    });
    if ($("btnSentinelRoam")) {
      const rOn = Boolean(state.sentinel.roamEnabled);
      $("btnSentinelRoam").textContent = rOn ? "ROAM: ON" : "ROAM: OFF";
      $("btnSentinelRoam").classList.toggle("text-pos", rOn);
    }
    if ($("btnSentinelAudio") && window.OctaviqAudio) {
      const on = Boolean(window.OctaviqAudio.enabled);
      $("btnSentinelAudio").textContent = on ? "AUDIO: ON" : "AUDIO: OFF";
      $("btnSentinelAudio").classList.toggle("text-pos", on);
    }
  } else if (state.sentinel && state.sentinel.roamEnabled) {
    state.sentinel.setRoamEnabled(true);
  }
  if (!state.sentinelTimer) {
    state.sentinelTimer = setInterval(updateSentinelClock, 1000);
  }
  setTimeout(() => {
    resizeCharts();
    if (state.sentinel && state.sentinel.roamEnabled) {
      state.sentinel._collectWaypoints();
    }
  }, 60);
  connectWebSocket();
  await Promise.all([
    loadAllLiveData(false),
    loadMarketChart(),
    loadQuantTelemetry(false),
    loadNews(),
    loadSettings(),
    loadOpsHealth(),
  ]);
  hydrateWatchlistQuotes(state.summary?.watchlist || ["BTC/USDT", "ETH/USDT", "SOL/USDT"]);

  if (!appHydrated) {
    appHydrated = true;
    const urlTab = new URLSearchParams(location.search).get("tab");
    if (
      urlTab &&
      ["live", "portfolio", "intelligence", "backtest", "analytics", "models", "settings"].includes(urlTab)
    ) {
      await switchTab(urlTab);
    }
  }
}

async function boot() {
  applyTheme(document.documentElement.getAttribute("data-theme") || "dark", false);
  applyMotionPreference(document.documentElement.getAttribute("data-motion") === "reduced", false);
  bindEvents();
  try {
    const me = await apiFetch("/api/auth/me");
    if (me.auth_enabled && !me.authenticated) {
      showAuthGate("");
      return;
    }
    hideAuthGate(me.username || "operator", Boolean(me.auth_enabled));
    await startAuthenticatedApp();
  } catch {
    showAuthGate("Gagal memeriksa status sesi.");
  }
}

window.addEventListener("DOMContentLoaded", boot);
