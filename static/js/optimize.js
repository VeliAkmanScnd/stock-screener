let optContractsLoaded = false;
let optAllContracts = [];
let optPollTimer = null;
let optReviewTimer = null;
let optPresets = [];
let optLastPayload = null;
let optJobId = null;
let optLastJobId = null;
let optSort = { key: "rank", dir: "asc" };
let optReviewState = null;
let optSearchPlan = null;
let optPlanTimer = null;
let optPlanSeq = 0;
let optStrategies = [];
let optPineParams = [];
/** Detached Bias grid mount point while ALMA/Pine UI is active. */
let optBiasMount = null;
const OPT_PINE_DEFAULT_SCAN = new Set([
  "rr",
  "alma_len",
  "per_len",
  "med_len",
  "med_mult",
  "swing_left",
  "reverse_opp",
]);
const OPT_PINE_SKIP_REF = new Set(["s1", "s2", "s3", "session_tz"]);

const OPT_MAX_COMBOS = 50000;

const OPT_SORT_DESC_DEFAULT = new Set([
  "win_rate",
  "profit_factor",
  "net_profit_pct",
  "trades",
]);

const OPT_AXIS = [
  ["ha_len", "optHaLenOn"],
  ["ha_len2", "optHaLen2On"],
  ["osc_len", "optOscLenOn"],
  ["ha_htf", "optHaHtfOn"],
  ["exit_mode", "optExitModeOn"],
  ["rr_mult", "optRrOn"],
  ["swing_bars", "optSwingOn"],
  ["tp_pct", "optTpPctOn"],
  ["sl_pct", "optSlPctOn"],
  ["max_same", "optMaxSameOn"],
  ["reverse_exit", "optReverseOn"],
  ["require_bar", "optRequireBarOn"],
];

function optEsc(s) {
  return String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/"/g, "&quot;");
}

function optStatus(msg, kind) {
  const el = document.querySelector("#optFormStatus");
  if (!el) return;
  el.textContent = msg || "";
  el.classList.toggle("ok", kind === "ok");
  el.classList.toggle("error", kind === "error");
}

function optCsv(id) {
  return (document.querySelector(id)?.value || "").trim();
}

function optNum(id, fallback) {
  const v = parseFloat(document.querySelector(id)?.value);
  return Number.isFinite(v) ? v : fallback;
}

function formatOptProgressLabel(label) {
  return String(label || "")
    .split(" · ")
    .map((part) => {
      const safe = optEsc(part);
      if (/kaldı\s*$/.test(part)) return `<span class="opt-progress-eta">${safe}</span>`;
      if (/geçti\s*$/.test(part)) return `<span class="opt-progress-elapsed">${safe}</span>`;
      return safe;
    })
    .join(" · ");
}

function setOptProgress(pct, label) {
  const wrap = document.querySelector("#optProgress");
  const bar = document.querySelector("#optProgressBar");
  const text = document.querySelector("#optProgressLabel");
  if (wrap) wrap.hidden = false;
  if (bar) bar.style.width = `${Math.max(0, Math.min(100, pct))}%`;
  if (text) text.innerHTML = formatOptProgressLabel(label || `${Math.round(pct)}%`);
}

function hideOptProgress() {
  const wrap = document.querySelector("#optProgress");
  if (wrap) wrap.hidden = true;
}

function setOptRunState(running) {
  const start = document.querySelector("#btnOptRun");
  const stops = document.querySelectorAll(".btn-opt-stop");
  if (start) start.disabled = !!running || optReviewRunning(optReviewState?.run);
  stops.forEach((btn) => {
    if (btn.id === "btnOptStop") btn.hidden = !running;
    btn.disabled = !running;
  });
}

function optBoolLabel(v) {
  return v ? "Açık" : "Kapalı";
}

function optExitLabel(mode) {
  if (mode === "Percent") return "Yüzde";
  if (mode === "Points") return "Points";
  return mode || "";
}

function syncOptExitFields() {
  const raw = document.querySelector("#optExitMode")?.value || "Swing RR";
  const both = document.querySelector("#optExitModeOn")?.checked && raw.includes(",");
  const swing = both || raw.includes("Swing");
  const pct = both || raw.includes("Percent") || raw.includes("Points");
  document.querySelectorAll(".opt-exit-swing").forEach((el) => {
    el.hidden = !swing;
  });
  document.querySelectorAll(".opt-exit-percent").forEach((el) => {
    el.hidden = !pct;
  });
  const onlyPts = raw.includes("Points") && !raw.includes("Percent");
  const onlyPct = raw.includes("Percent") && !raw.includes("Points");
  const tpLbl = document.querySelector("#optTpLabel");
  const slLbl = document.querySelector("#optSlLabel");
  if (tpLbl) tpLbl.textContent = onlyPts ? "TP (Points)" : onlyPct ? "TP %" : "TP";
  if (slLbl) slLbl.textContent = onlyPts ? "SL (Points)" : onlyPct ? "SL %" : "SL";
}

function syncOptAxisUi() {
  document.querySelectorAll("[data-opt-axis]").forEach((el) => {
    const on = el.querySelector(".opt-enable")?.checked;
    el.classList.toggle("opt-field-fixed", !on);
    const firstSpan = el.querySelector(".opt-range-row > label:first-child > span");
    if (firstSpan) firstSpan.textContent = on ? "Başlangıç" : "Değer";
  });
  syncOptExitFields();
  syncOptGridHint();
}

function optSpanCount(start, step, stop, integer) {
  let a = Number(start);
  let b = Number(stop);
  let s = Math.abs(Number(step));
  if (!Number.isFinite(a) || !Number.isFinite(b)) return 1;
  if (!Number.isFinite(s) || s === 0) s = 1;
  if (a > b) {
    const tmp = a;
    a = b;
    b = tmp;
  }
  const out = [];
  let x = a;
  for (let i = 0; i < 400; i += 1) {
    const val = integer ? Math.round(x) : x;
    if (!out.length || out[out.length - 1] !== val) out.push(val);
    const nxt = x + s;
    if (nxt > b + s * 1e-9) break;
    x = nxt;
  }
  return Math.max(1, out.length);
}

function optSelectValueCount(id) {
  const raw = document.querySelector(id)?.value || "";
  const parts = raw.split(",").map((p) => p.trim()).filter(Boolean);
  return Math.max(1, new Set(parts).size);
}

function estimateOptPineGridSize(grid) {
  const src = grid || {};
  let n = 1;
  Object.values(src).forEach((spec) => {
    if (!spec || typeof spec !== "object") return;
    if (!spec.enabled) return;
    if (spec.type === "session") {
      const startCount = Math.max(
        1,
        optSpanCount(spec.start_from ?? 0, spec.start_step ?? 15, spec.start_to ?? spec.start_from ?? 0, true),
      );
      const endCount = Math.max(
        1,
        optSpanCount(spec.end_from ?? 0, spec.end_step ?? 15, spec.end_to ?? spec.end_from ?? 0, true),
      );
      // same-minute windows skipped server-side; approximate product
      n *= Math.max(1, startCount * endCount);
      return;
    }
    if (spec.type === "bool") {
      n *= spec.mode === "both" ? 2 : 1;
      return;
    }
    if (spec.type === "string" || spec.type === "enum" || Array.isArray(spec.values)) {
      const vals = Array.isArray(spec.values) ? spec.values : [];
      n *= Math.max(1, vals.length || 1);
      return;
    }
    if (spec.type === "int" || spec.type === "float") {
      n *= Math.max(
        1,
        optSpanCount(spec.start, spec.step, spec.stop, spec.type === "int"),
      );
    }
  });
  return Math.max(1, n);
}

function estimateOptGridSize() {
  if (isOptPineMode()) {
    return estimateOptPineGridSize(collectOptPineParamGrid());
  }
  const flags = collectOptFlags();
  const axis = (on, base, fallback, integer) => {
    if (!on) return 1;
    const spec = optRange(base, fallback);
    return optSpanCount(spec.start, spec.step, spec.stop, integer);
  };
  const exitCount = flags.exit_mode ? optSelectValueCount("#optExitMode") : 1;
  const exitRaw = document.querySelector("#optExitMode")?.value || "Swing RR";
  const onlySwing = !exitRaw.includes("Percent") && !exitRaw.includes("Points");
  const onlyPct = (exitRaw.includes("Percent") || exitRaw.includes("Points")) && !exitRaw.includes("Swing");
  let n = 1;
  n *= axis(flags.ha_len, "optHaLen", [48, 16, 80], true);
  n *= axis(flags.ha_len2, "optHaLen2", [72, 24, 96], true);
  n *= axis(flags.osc_len, "optOscLen", [7, 4, 11], true);
  n *= axis(flags.ha_htf, "optHaHtf", [30, 15, 30], true);
  n *= exitCount;
  n *= onlyPct ? 1 : axis(flags.rr_mult, "optRr", [1.2, 0.4, 2], false);
  n *= onlyPct ? 1 : axis(flags.swing_bars, "optSwing", [8, 3, 11], true);
  n *= onlySwing ? 1 : axis(flags.tp_pct, "optTpPct", [1.5, 0.5, 2.5], false);
  n *= onlySwing ? 1 : axis(flags.sl_pct, "optSlPct", [0.8, 0.35, 1.5], false);
  n *= axis(flags.max_same, "optMaxSame", [1, 1, 2], true);
  n *= flags.reverse_exit ? optSelectValueCount("#optReverse") : 1;
  n *= flags.require_bar ? optSelectValueCount("#optRequireBar") : 1;
  return n;
}

function fmtOptInt(n) {
  return Number(n || 0).toLocaleString("tr-TR");
}

function formatOptSearchPlan(plan) {
  if (!plan) return "";
  if (plan.mode === "alma_iu") {
    const space = fmtOptInt(plan.space || 0);
    const axes = plan.axes || [];
    const axisBit = axes.length
      ? `${axes.length} eksen (${axes.slice(0, 8).join(", ")}${axes.length > 8 ? "…" : ""})`
      : "açık eksen yok (tek set)";
    const capped = (plan.space || 0) > OPT_MAX_COMBOS;
    return `ALMA_IU Pine ızgarası · ${axisBit} · ~${space} set${capped ? ` (maks. ${fmtOptInt(OPT_MAX_COMBOS)} ile sınırlanır)` : ""} · 1 tur. Kalan süre progress çubuğunda güncellenir.`;
  }
  const space = fmtOptInt(plan.space);
  const cap = fmtOptInt(plan.cap);
  const scanAll = !!document.querySelector("#optScanAll")?.checked;
  if (plan.mode !== "refine") {
    if (scanAll) {
      if (plan.space > OPT_MAX_COMBOS) {
        return `Tamamını tara: ${space} set, 1 tur. ${fmtOptInt(OPT_MAX_COMBOS)}’i geçiyor — başlamadan teyit istenir; süre saatler veya bir gün olabilir.`;
      }
      return `Tamamını tara: ${space} set, 1 tur.`;
    }
    return `Izgara ${space} set. Maks. ${cap} → 1 tur, tamamı taranır.`;
  }
  const steps = (plan.strides || []).join(" → ");
  const tours = plan.tours || (plan.strides || []).length;
  const extra = plan.extra_tours || 0;
  if (plan.tour1_discovery) {
    if (plan.dense_neighborhood) {
      const radii = (plan.strides || []).map((s) => `±${s}`).join(" → ");
      const cover = plan.ha_cover === "ha_len+ha_len2"
        ? "Tur 1 her HA period × smooth çiftini swing 9/4 ve RR 1 ile tarar, kalan Sobol."
        : plan.ha_cover === "ha_len2"
          ? "Tur 1 her HA smoothing değerini tarar, diğerleri Sobol."
          : "Tur 1 her HA period değerini tarar, smooth ve diğerleri Sobol.";
      return `Izgara ${space} set. ${tours} tur (keşif + ${radii} sıkı komşuluk). ${cover} Sonra tohum çevresi atlamadan taranır.`;
    }
    return `Izgara ${space} set. ${tours} tur (keşif + ${steps}, +${extra} kademe). Tur 1 Sobol ${cap} tam adım; sonra kâr ve WR cepleri ayrı sıkılaşır.`;
  }
  const t1 = fmtOptInt(plan.tour1_space);
  if (plan.tour1_sampled) {
    return `Izgara ${space} set. ${tours} tur${extra}: ${steps}. Tur 1 hâlâ ${t1} → Sobol ${cap}. Izgarayı daraltabilirsiniz.`;
  }
  return `Izgara ${space} set. ${tours} tur${extra}: ${steps}. Tur 1 tam ${t1} set, sonra kazanan cepler.`;
}

function scheduleOptSearchPlan() {
  if (optPlanTimer) clearTimeout(optPlanTimer);
  optPlanTimer = setTimeout(() => {
    optPlanTimer = null;
    loadOptSearchPlan();
  }, 280);
}

async function loadOptSearchPlan() {
  const hint = document.querySelector("#optGridHint");
  if (!hint) return;
  const body = collectOptBody();
  if (!body.symbol) body.symbol = "PLAN";
  const seq = (optPlanSeq += 1);
  if (body.strategy === "alma_iu" || body.pine_script_id) {
    const grid = body.pine_param_grid || {};
    const scanned = Object.entries(grid).filter(([, s]) => s && s.enabled).map(([k]) => k);
    const space = estimateOptPineGridSize(grid);
    optSearchPlan = {
      mode: "alma_iu",
      tours: 1,
      space,
      cap: OPT_MAX_COMBOS,
      axes: scanned,
    };
    hint.textContent = formatOptSearchPlan(optSearchPlan);
    return;
  }
  try {
    const res = await apiFetch("/api/optimize/plan", {
      method: "POST",
      body: JSON.stringify(body),
    });
    const plan = await res.json().catch(() => ({}));
    if (seq !== optPlanSeq) return;
    if (!res.ok) throw new Error(plan.detail || "Plan alınamadı");
    optSearchPlan = plan;
    hint.textContent = formatOptSearchPlan(plan);
  } catch (_err) {
    if (seq !== optPlanSeq) return;
  }
}

function syncOptGridHint() {
  const hint = document.querySelector("#optGridHint");
  if (!hint) return;
  const scanAll = !!document.querySelector("#optScanAll")?.checked;
  const maxEl = document.querySelector("#optMaxCombos");
  if (maxEl) maxEl.disabled = scanAll;
  if (optSearchPlan) {
    hint.textContent = formatOptSearchPlan(optSearchPlan);
  }
  scheduleOptSearchPlan();
}

function collectOptFlags() {
  const out = {};
  OPT_AXIS.forEach(([key, id]) => {
    out[key] = !!document.querySelector(`#${id}`)?.checked;
  });
  return out;
}

function applyOptFlags(flags) {
  const src = flags || {};
  OPT_AXIS.forEach(([key, id]) => {
    const el = document.querySelector(`#${id}`);
    if (!el) return;
    if (key in src) el.checked = !!src[key];
  });
  syncOptAxisUi();
}

function pineOverridesFromRow(params) {
  if (params?.pine_overrides && typeof params.pine_overrides === "object") {
    return {
      strategy: params.strategy || "alma_iu",
      pine_overrides: params.pine_overrides,
      ha_len: params.ha_len,
      ha_len2: params.ha_len2,
      osc_len: params.osc_len,
      rrMult: params.rrMult,
      swingBars: params.swingBars,
      reverse_exit: params.reverse_exit,
    };
  }
  return {
    ha_len: params.ha_len,
    ha_len2: params.ha_len2,
    osc_len: params.osc_len,
    ha_htf: params.ha_htf || "30",
    exitMode: params.exitMode,
    rrMult: params.rrMult,
    swingBars: params.swingBars,
    tp_pct: params.tp_pct,
    sl_pct: params.sl_pct,
    allow_long: params.allow_long,
    allow_short: params.allow_short,
    reverse_exit: params.reverse_exit,
    require_bar: params.require_bar,
    maxSame: params.maxSame,
  };
}

function optFilterNum(id) {
  const el = document.querySelector(id);
  if (!el || String(el.value).trim() === "") return null;
  const v = parseFloat(el.value);
  return Number.isFinite(v) ? v : null;
}

function optRowValue(row, key) {
  const p = row.params || {};
  if (key in row && key !== "params") return row[key];
  if (key === "reverse_exit") return p.reverse_exit ? 1 : 0;
  if (key === "require_bar") return p.require_bar ? 1 : 0;
  if (key === "exitMode") return optExitLabel(p.exitMode);
  if (key === "ha_htf") return p.ha_htf || "";
  if (key === "alma_len") return p.alma_len ?? p.ha_len;
  if (key === "med_len") return p.med_len ?? p.ha_len2;
  if (key === "per_len") return p.per_len ?? p.osc_len;
  if (key === "pine_summary") return optAlmaPineSummary(p);
  return p[key];
}

function optRowHaystack(row) {
  const p = row.params || {};
  return [
    row.rank,
    row.win_rate,
    row.profit_factor,
    row.net_profit_pct,
    row.max_drawdown,
    row.trades,
    p.alma_len ?? p.ha_len,
    p.med_len ?? p.ha_len2,
    p.per_len ?? p.osc_len,
    p.med_mult,
    p.ha_len,
    p.ha_len2,
    p.osc_len,
    p.ha_htf,
    optExitLabel(p.exitMode),
    p.rrMult,
    p.swingBars,
    p.tp_pct,
    p.sl_pct,
    optBoolLabel(p.reverse_exit),
    optBoolLabel(p.require_bar),
    p.maxSame,
    optAlmaPineSummary(p),
  ]
    .map((v) => String(v ?? "").toLowerCase())
    .join(" ");
}

function filterOptRows(rows) {
  const passedOnly = !!document.querySelector("#optFilterPassed")?.checked;
  const minWr = optFilterNum("#optFilterWr");
  const minPf = optFilterNum("#optFilterPf");
  const minProfit = optFilterNum("#optFilterProfit");
  const maxDd = optFilterNum("#optFilterDd");
  const minTrades = optFilterNum("#optFilterTrades");
  const q = (document.querySelector("#optFilterText")?.value || "").trim().toLowerCase();
  return rows.filter((r) => {
    if (passedOnly && !r.passed) return false;
    if (minWr != null && Number(r.win_rate) < minWr) return false;
    if (minPf != null && Number(r.profit_factor) < minPf) return false;
    if (minProfit != null && Number(r.net_profit_pct) < minProfit) return false;
    if (maxDd != null && Number(r.max_drawdown) > maxDd) return false;
    if (minTrades != null && Number(r.trades) < minTrades) return false;
    if (q && !optRowHaystack(r).includes(q)) return false;
    return true;
  });
}

function sortOptRows(rows) {
  const key = optSort.key || "rank";
  const mul = optSort.dir === "desc" ? -1 : 1;
  return [...rows].sort((a, b) => {
    const av = optRowValue(a, key);
    const bv = optRowValue(b, key);
    if (typeof av === "string" || typeof bv === "string") {
      const cmp = String(av ?? "").localeCompare(String(bv ?? ""), "tr", { numeric: true });
      return mul * (cmp || (a.rank || 0) - (b.rank || 0));
    }
    const an = Number(av);
    const bn = Number(bv);
    if (!Number.isFinite(an) && !Number.isFinite(bn)) return (a.rank || 0) - (b.rank || 0);
    if (!Number.isFinite(an)) return 1;
    if (!Number.isFinite(bn)) return -1;
    if (an === bn) return (a.rank || 0) - (b.rank || 0);
    return mul * (an - bn);
  });
}

function syncOptSortHeaders() {
  document.querySelectorAll(".opt-results-table th[aria-sort]").forEach((th) => {
    const btn = th.querySelector("[data-opt-sort]");
    const key = btn?.getAttribute("data-opt-sort");
    if (key && key === optSort.key) th.setAttribute("aria-sort", optSort.dir === "desc" ? "descending" : "ascending");
    else th.setAttribute("aria-sort", "none");
  });
}

function syncOptResultHeaders(alma) {
  const head = document.querySelector(".opt-results-table thead tr");
  if (!head) return;
  if (alma) {
    head.innerHTML = `
      <th aria-sort="none"><button type="button" class="opt-sort" data-opt-sort="rank">#</button></th>
      <th aria-sort="none"><button type="button" class="opt-sort" data-opt-sort="win_rate">WR %</button></th>
      <th aria-sort="none"><button type="button" class="opt-sort" data-opt-sort="profit_factor">PF</button></th>
      <th aria-sort="none"><button type="button" class="opt-sort" data-opt-sort="net_profit_pct">Kâr %</button></th>
      <th aria-sort="none"><button type="button" class="opt-sort" data-opt-sort="max_drawdown">DD %</button></th>
      <th aria-sort="none"><button type="button" class="opt-sort" data-opt-sort="trades">İşlem</button></th>
      <th aria-sort="none"><button type="button" class="opt-sort" data-opt-sort="alma_len">ALMA</button></th>
      <th aria-sort="none"><button type="button" class="opt-sort" data-opt-sort="med_len">Med</button></th>
      <th aria-sort="none"><button type="button" class="opt-sort" data-opt-sort="per_len">Per</button></th>
      <th aria-sort="none"><button type="button" class="opt-sort" data-opt-sort="med_mult">Med×</button></th>
      <th aria-sort="none"><button type="button" class="opt-sort" data-opt-sort="rrMult">RR</button></th>
      <th aria-sort="none"><button type="button" class="opt-sort" data-opt-sort="swingBars">Swing</button></th>
      <th aria-sort="none"><button type="button" class="opt-sort" data-opt-sort="exitMode">SL</button></th>
      <th aria-sort="none"><button type="button" class="opt-sort" data-opt-sort="reverse_exit">Rev</button></th>
      <th aria-sort="none"><button type="button" class="opt-sort" data-opt-sort="pine_summary">Pine</button></th>
      <th></th>`;
  } else {
    head.innerHTML = `
      <th aria-sort="none"><button type="button" class="opt-sort" data-opt-sort="rank">#</button></th>
      <th aria-sort="none"><button type="button" class="opt-sort" data-opt-sort="win_rate">WR %</button></th>
      <th aria-sort="none"><button type="button" class="opt-sort" data-opt-sort="profit_factor">PF</button></th>
      <th aria-sort="none"><button type="button" class="opt-sort" data-opt-sort="net_profit_pct">Kâr %</button></th>
      <th aria-sort="none"><button type="button" class="opt-sort" data-opt-sort="max_drawdown">DD %</button></th>
      <th aria-sort="none"><button type="button" class="opt-sort" data-opt-sort="trades">İşlem</button></th>
      <th aria-sort="none"><button type="button" class="opt-sort" data-opt-sort="ha_len">HA</button></th>
      <th aria-sort="none"><button type="button" class="opt-sort" data-opt-sort="ha_len2">Smooth</button></th>
      <th aria-sort="none"><button type="button" class="opt-sort" data-opt-sort="osc_len">Osc</button></th>
      <th aria-sort="none"><button type="button" class="opt-sort" data-opt-sort="ha_htf">HTF</button></th>
      <th aria-sort="none"><button type="button" class="opt-sort" data-opt-sort="exitMode">Çıkış</button></th>
      <th aria-sort="none"><button type="button" class="opt-sort" data-opt-sort="rrMult">RR</button></th>
      <th aria-sort="none"><button type="button" class="opt-sort" data-opt-sort="swingBars">Swing</button></th>
      <th aria-sort="none"><button type="button" class="opt-sort" data-opt-sort="tp_pct">TP %</button></th>
      <th aria-sort="none"><button type="button" class="opt-sort" data-opt-sort="sl_pct">SL %</button></th>
      <th aria-sort="none"><button type="button" class="opt-sort" data-opt-sort="reverse_exit">Rev</button></th>
      <th aria-sort="none"><button type="button" class="opt-sort" data-opt-sort="require_bar">Mum</button></th>
      <th aria-sort="none"><button type="button" class="opt-sort" data-opt-sort="maxSame">Same</button></th>
      <th></th>`;
  }
}

function optAlmaPineSummary(p) {
  const over = p?.pine_overrides;
  if (!over || typeof over !== "object") return "—";
  const skip = new Set([
    "scan_side",
    "alma_len",
    "med_len",
    "per_len",
    "med_mult",
    "rr",
    "swing_left",
    "swing_right",
    "reverse_opp",
    "sl_mode",
    "tp_mode",
  ]);
  const bits = [];
  for (const [k, v] of Object.entries(over)) {
    if (skip.has(k) || v === undefined || v === null || v === "") continue;
    bits.push(`${k}=${v}`);
    if (bits.length >= 4) break;
  }
  return bits.length ? bits.join(" · ") : "—";
}

function paintOptTable() {
  const body = document.querySelector("#optResultBody");
  const countEl = document.querySelector("#optResultCount");
  const tools = document.querySelector("#optResultTools");
  if (!body) return;
  const alma = isAlmaOptPayload();
  const colSpan = alma ? 16 : 19;
  syncOptResultHeaders(alma);
  const all = optLastPayload?.results || [];
  if (tools) tools.hidden = all.length === 0;
  syncOptExportButtons(all.length);
  if (!all.length) {
    if (countEl) {
      countEl.hidden = true;
      countEl.textContent = "";
    }
    const err = optLastPayload?.error ? ` ${optLastPayload.error}` : "";
    const waiting = optLastPayload?.partial || !!optJobId;
    body.innerHTML = waiting
      ? `<tr class="empty"><td colspan="${colSpan}">Sonuçlar bulundukça burada listelenir.</td></tr>`
      : `<tr class="empty"><td colspan="${colSpan}">Eşikleri geçen (veya yakın) set yok.${optEsc(err)}</td></tr>`;
    return;
  }
  const filtered = sortOptRows(filterOptRows(all));
  if (countEl) {
    countEl.hidden = false;
    countEl.textContent = `${filtered.length} / ${all.length} satır gösteriliyor`;
  }
  if (!filtered.length) {
    body.innerHTML = `<tr class="empty"><td colspan="${colSpan}">Filtreye uyan satır yok.</td></tr>`;
    return;
  }
  body.innerHTML = filtered
    .map((r) => {
      const p = r.params || {};
      const cls = [r.passed ? "opt-row-pass" : "opt-row-fail", r.tag === "referans" ? "opt-row-ref" : ""]
        .filter(Boolean)
        .join(" ");
      const json = optEsc(JSON.stringify(pineOverridesFromRow(p)));
      const rankLabel = r.tag === "referans" ? `${r.rank} · Ref` : r.rank;
      if (alma) {
        const almaLen = p.alma_len ?? p.ha_len ?? "";
        const medLen = p.med_len ?? p.ha_len2 ?? "";
        const perLen = p.per_len ?? p.osc_len ?? "";
        return `<tr class="${cls}">
          <td>${rankLabel}</td>
          <td>${r.win_rate}</td>
          <td>${r.profit_factor}</td>
          <td>${r.net_profit_pct}</td>
          <td>${r.max_drawdown}</td>
          <td>${r.trades}</td>
          <td>${almaLen}</td>
          <td>${medLen}</td>
          <td>${perLen}</td>
          <td>${p.med_mult ?? ""}</td>
          <td>${p.rrMult ?? ""}</td>
          <td>${p.swingBars ?? ""}</td>
          <td>${optEsc(p.exitMode || "")}</td>
          <td>${optBoolLabel(p.reverse_exit)}</td>
          <td title="${optEsc(optAlmaPineSummary(p))}">${optEsc(optAlmaPineSummary(p))}</td>
          <td><div class="opt-row-actions">
            <button type="button" class="btn secondary btn-sm" data-opt-chart="${json}">Grafik</button>
            <button type="button" class="btn secondary btn-sm" data-opt-copy="${json}">Kopyala</button>
          </div></td>
        </tr>`;
      }
      return `<tr class="${cls}">
        <td>${rankLabel}</td>
        <td>${r.win_rate}</td>
        <td>${r.profit_factor}</td>
        <td>${r.net_profit_pct}</td>
        <td>${r.max_drawdown}</td>
        <td>${r.trades}</td>
        <td>${p.ha_len ?? ""}</td>
        <td>${p.ha_len2 ?? ""}</td>
        <td>${p.osc_len ?? ""}</td>
        <td>${optEsc(p.ha_htf || "chart")}</td>
        <td>${optEsc(optExitLabel(p.exitMode))}</td>
        <td>${p.exitMode === "Percent" || p.exitMode === "Points" ? "—" : (p.rrMult ?? "")}</td>
        <td>${p.exitMode === "Percent" || p.exitMode === "Points" ? "—" : (p.swingBars ?? "")}</td>
        <td>${p.exitMode === "Percent" || p.exitMode === "Points" ? (p.tp_pct ?? "") : "0"}</td>
        <td>${p.exitMode === "Percent" || p.exitMode === "Points" ? (p.sl_pct ?? "") : "0"}</td>
        <td>${optBoolLabel(p.reverse_exit)}</td>
        <td>${optBoolLabel(p.require_bar)}</td>
        <td>${p.maxSame ?? ""}</td>
        <td><div class="opt-row-actions">
          <button type="button" class="btn secondary btn-sm" data-opt-chart="${json}">Grafik</button>
          <button type="button" class="btn secondary btn-sm" data-opt-copy="${json}">Kopyala</button>
        </div></td>
      </tr>`;
    })
    .join("");
  body.querySelectorAll("[data-opt-copy]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const text = btn.getAttribute("data-opt-copy") || "";
      try {
        await navigator.clipboard.writeText(text);
        optStatus("Parametreler kopyalandı — alarm formuna yapıştırabilirsiniz.", "ok");
      } catch {
        optStatus(text, "ok");
      }
    });
  });
  body.querySelectorAll("[data-opt-chart]").forEach((btn) => {
    btn.addEventListener("click", () => openOptChart(btn.getAttribute("data-opt-chart")));
  });
}

function optMetricLine(row) {
  if (!row) return "—";
  return `WR ${row.win_rate} · PF ${row.profit_factor} · Kâr ${row.net_profit_pct}% · DD ${row.max_drawdown}% · ${row.trades} işlem`;
}

function renderOptCompare(payload) {
  const card = document.querySelector("#optCompareCard");
  if (!card) return;
  const ref = payload?.reference;
  const best = payload?.best;
  if (!ref && !best) {
    card.hidden = true;
    card.innerHTML = "";
    return;
  }
  const alma = isAlmaOptPayload(payload);
  let note = payload?.coverage_note || "";
  if (ref && best) {
    if (best.profit_factor > ref.profit_factor && best.net_profit_pct > ref.net_profit_pct) {
      note = `${note ? `${note} ` : ""}Taramada referanstan daha yüksek PF ve kâr var.`;
    } else if (best.profit_factor > ref.profit_factor) {
      note = `${note ? `${note} ` : ""}Taramada daha yüksek PF var; kârı da kontrol edin.`;
    } else {
      note = `${note ? `${note} ` : ""}Referans bu örneklemde PF açısından önde veya eşit.`;
    }
  }
  const refTitle = alma ? "Pine referans" : "Manuel referans";
  const stratBit = payload?.strategy_name
    ? `<p class="hint">${optEsc(payload.strategy_name)}${alma ? " · ALMA_IU" : ""}</p>`
    : alma
      ? `<p class="hint">ALMA_IU</p>`
      : "";
  card.hidden = false;
  card.innerHTML = `
    ${stratBit}
    <div class="opt-compare-item">
      <h3>${refTitle}</h3>
      <p>${ref ? optEsc(optMetricLine(ref)) : "Bu taramaya referans eklenmedi."}</p>
    </div>
    <div class="opt-compare-item">
      <h3>Taramanın en iyisi</h3>
      <p>${best ? optEsc(optMetricLine(best)) : "Eşikleri geçen tarama seti yok."}</p>
    </div>
    ${note ? `<p class="opt-compare-note">${optEsc(note)}</p>` : ""}
  `;
}

function renderOptResults(payload, live) {
  optLastPayload = payload || {};
  if (!live) optSort = { key: "rank", dir: "asc" };
  const title = document.querySelector("#optResultTitle");
  const hint = document.querySelector("#optResultHint");
  const passed = optLastPayload.passed ?? 0;
  const tested = optLastPayload.tested ?? 0;
  const space = optLastPayload.grid_size || 0;
  if (title) {
    const liveBit = optLastPayload.partial ? " · taranıyor" : "";
    const stratBit = optLastPayload.strategy_name
      ? ` · ${optLastPayload.strategy_name}`
      : optLastPayload.strategy === "alma_iu"
        ? " · ALMA_IU"
        : "";
    title.textContent = `${optLastPayload.symbol || ""} sonuçları${stratBit}${liveBit}`;
  }
  if (hint) {
    const refine = optLastPayload.refine;
    let comboBit;
    if (refine && refine.mode === "refine") {
      const steps = refine.dense_neighborhood
        ? (refine.strides || []).map((s) => `±${s}`).join("→")
        : (refine.strides || []).join("→");
      comboBit = `${refine.tours || (refine.strides || []).length} tur (${steps}) · ${tested} set / ${fmtOptInt(space)} olası`;
    } else if (space > tested) {
      comboBit = `${tested} ${optLastPayload.sampling === "qmc" ? "Sobol/LHS örnek" : "örnek"} / ${fmtOptInt(space)} olası`;
    } else {
      comboBit = `${tested} kombinasyon`;
    }
    const liveBit = optLastPayload.partial ? " · taranıyor" : "";
    const req = optLastPayload.requested_days;
    const act = optLastPayload.actual_days;
    const coverBit =
      req != null && act != null ? ` · veri ${act}/${req} gün` : "";
    const rangeBit = optLastPayload.scan_range
      ? optLastPayload.scan_range
      : `${optChartDate(optLastPayload.from)} → ${optChartDate(optLastPayload.to)}`;
    const stepBit =
      optLastPayload.bar_step_min != null ? ` (ortalama ${optLastPayload.bar_step_min} dk aralık)` : "";
    const tfBit = optLastPayload.timeframe ? `${optLastPayload.timeframe} · ` : "";
    hint.textContent = `${tfBit}Taranan aralık: ${rangeBit} · ${optLastPayload.bars || 0} bar${stepBit}${coverBit} · ${comboBit} · ${passed} eşik geçti${liveBit}`;
    hint.classList.toggle("error", optLastPayload.coverage_ok === false);
  }
  const coverEl = document.querySelector("#optCoverageWarn");
  if (coverEl) {
    const note = optLastPayload.coverage_note || "";
    coverEl.hidden = !note;
    coverEl.textContent = note;
  }
  renderOptCompare(optLastPayload);
  syncOptSortHeaders();
  paintOptTable();
}

function optChartMoney(n) {
  return Number(n || 0).toLocaleString("tr-TR", { maximumFractionDigits: 0 });
}

function optChartPct(n, digits = 2) {
  const v = Number(n) || 0;
  const sign = v > 0 ? "+" : "";
  return `${sign}${v.toFixed(digits)}%`;
}

function optMonthLabel(period) {
  const names = ["Oca", "Şub", "Mar", "Nis", "May", "Haz", "Tem", "Ağu", "Eyl", "Eki", "Kas", "Ara"];
  const [y, m] = String(period || "").split("-");
  const i = Number(m) - 1;
  const label = names[i] || m || period;
  return Number(m) === 1 ? `${label} ${y}` : label;
}

function optChartDate(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return String(iso).slice(0, 10);
  return d.toLocaleDateString("tr-TR", { day: "numeric", month: "short", year: "numeric" });
}

function renderOptChartSvg(data) {
  const points = data.equity || [];
  const months = data.months || [];
  const width = 980;
  const height = 520;
  const pad = { left: 62, right: 18, top: 14, bottom: 34 };
  const equityH = 318;
  const barH = 108;
  const barTop = pad.top + equityH + 28;
  const innerW = width - pad.left - pad.right;
  const eqs = points.map((p) => Number(p.equity) || 0);
  const lo = Math.min(...eqs, data.start_equity || 0);
  const hi = Math.max(...eqs, data.start_equity || 0);
  const span = hi - lo || 1;
  const yEq = (v) => pad.top + (1 - (v - lo) / span) * equityH;
  const xEq = (i) => pad.left + (points.length <= 1 ? innerW / 2 : (i / (points.length - 1)) * innerW);
  const line = points
    .map((p, i) => `${i ? "L" : "M"}${xEq(i).toFixed(1)},${yEq(p.equity).toFixed(1)}`)
    .join(" ");
  const area = points.length
    ? `${line} L${xEq(points.length - 1).toFixed(1)},${(pad.top + equityH).toFixed(1)} L${xEq(0).toFixed(1)},${(pad.top + equityH).toFixed(1)} Z`
    : "";
  const yTicks = 4;
  const grid = Array.from({ length: yTicks + 1 }, (_, i) => {
    const val = hi - (span * i) / yTicks;
    const y = yEq(val).toFixed(1);
    return `<line x1="${pad.left}" y1="${y}" x2="${width - pad.right}" y2="${y}" class="opt-chart-grid"/>
      <text x="${pad.left - 8}" y="${y}" class="opt-chart-axis" text-anchor="end" dominant-baseline="middle">${optChartMoney(val)}</text>`;
  }).join("");
  const xLabels = points
    .map((p, i) => {
      const show = points.length <= 8 || i === 0 || i === points.length - 1 || i % Math.ceil(points.length / 6) === 0;
      if (!show) return "";
      return `<text x="${xEq(i).toFixed(1)}" y="${pad.top + equityH + 16}" class="opt-chart-axis" text-anchor="middle">${optEsc(optChartDate(p.t))}</text>`;
    })
    .join("");
  const dots = points
    .map((p, i) => {
      if (i === 0) return "";
      const title = `${optChartDate(p.t)} · ${optChartMoney(p.equity)} · ${optChartPct(p.pnl_pct)}`;
      return `<circle cx="${xEq(i).toFixed(1)}" cy="${yEq(p.equity).toFixed(1)}" r="3.2" class="opt-chart-dot"><title>${optEsc(title)}</title></circle>`;
    })
    .join("");
  const pnls = months.map((m) => Number(m.pnl) || 0);
  const maxAbs = Math.max(1, ...pnls.map((v) => Math.abs(v)));
  const zeroY = barTop + barH / 2;
  const barW = months.length ? Math.min(36, (innerW / months.length) * 0.62) : 16;
  const bars = months
    .map((m, i) => {
      const xCenter = pad.left + (months.length <= 1 ? innerW / 2 : ((i + 0.5) / months.length) * innerW);
      const pnl = Number(m.pnl) || 0;
      const h = (Math.abs(pnl) / maxAbs) * (barH / 2 - 4);
      const y = pnl >= 0 ? zeroY - h : zeroY;
      const cls = pnl >= 0 ? "opt-chart-bar-up" : "opt-chart-bar-down";
      return `<rect x="${(xCenter - barW / 2).toFixed(1)}" y="${y.toFixed(1)}" width="${barW.toFixed(1)}" height="${Math.max(1.5, h).toFixed(1)}" class="${cls}" rx="2">
        <title>${optEsc(`${optMonthLabel(m.period)} · ${optChartMoney(pnl)}`)}</title>
      </rect>
      <text x="${xCenter.toFixed(1)}" y="${barTop + barH + 16}" class="opt-chart-axis" text-anchor="middle">${optEsc(optMonthLabel(m.period))}</text>`;
    })
    .join("");
  return `<svg viewBox="0 0 ${width} ${height}" class="opt-chart-svg" role="img" aria-label="Strateji sermaye grafiği">
    <defs>
      <linearGradient id="optChartFill" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0%" stop-color="#26a69a" stop-opacity="0.28"/>
        <stop offset="100%" stop-color="#26a69a" stop-opacity="0"/>
      </linearGradient>
    </defs>
    <rect x="${pad.left}" y="${pad.top}" width="${innerW}" height="${equityH}" class="opt-chart-plot"/>
    ${grid}
    ${area ? `<path d="${area}" class="opt-chart-area"/>` : ""}
    ${line ? `<path d="${line}" class="opt-chart-line"/>` : ""}
    ${dots}
    ${xLabels}
    <rect x="${pad.left}" y="${barTop}" width="${innerW}" height="${barH}" class="opt-chart-plot"/>
    <line x1="${pad.left}" y1="${zeroY}" x2="${width - pad.right}" y2="${zeroY}" class="opt-chart-grid"/>
    ${bars || `<text x="${width / 2}" y="${zeroY}" class="opt-chart-axis" text-anchor="middle">Aylık kâr/zarar yok</text>`}
  </svg>`;
}

function renderOptChartStats(data) {
  const m = data.metrics || {};
  const net = Number(m.net_profit_pct) || 0;
  const items = [
    ["Toplam kâr", optChartPct(net), net >= 0 ? "up" : "down"],
    ["Sermaye", `${optChartMoney(data.start_equity)} → ${optChartMoney(data.end_equity)}`, net >= 0 ? "up" : "down"],
    ["Maks. düşüş", `${Number(m.max_drawdown || 0).toFixed(2)}%`, "down"],
    ["Kârlı işlem", `${m.wins || 0}/${m.trades || 0} · WR ${Number(m.win_rate || 0).toFixed(2)}%`, ""],
    ["Kâr faktörü", Number(m.profit_factor || 0).toFixed(3), Number(m.profit_factor) >= 1 ? "up" : "down"],
  ];
  return items
    .map(([label, value, cls]) => `<div class="opt-chart-stat ${cls}"><span>${label}</span><strong>${optEsc(value)}</strong></div>`)
    .join("");
}

function bindOptChartLightDismiss(dialog) {
  if (!dialog || "closedBy" in HTMLDialogElement.prototype) return;
  let pressedOutside = false;
  const outside = (e) => {
    const r = dialog.getBoundingClientRect();
    return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
  };
  dialog.addEventListener("pointerdown", (e) => {
    pressedOutside = outside(e);
  });
  dialog.addEventListener("pointerup", (e) => {
    if (pressedOutside && outside(e) && dialog.open) dialog.close();
  });
}

async function openOptChart(raw, extra) {
  const dialog = document.querySelector("#optChartDialog");
  const wrap = document.querySelector("#optChartWrap");
  const title = document.querySelector("#optChartTitle");
  const meta = document.querySelector("#optChartMeta");
  const stats = document.querySelector("#optChartStats");
  if (!dialog || !wrap) return;
  let params = {};
  try {
    params = JSON.parse(raw || "{}");
  } catch {
    optStatus("Grafik parametresi okunamadı.", "error");
    return;
  }
  const payload = optLastPayload || {};
  const ctx = extra || {};
  const symbol = ctx.symbol || payload.symbol;
  const timeframe = ctx.timeframe || payload.timeframe || "15m";
  const period = ctx.period || payload.period || "60d";
  const jobId = "job_id" in ctx ? (ctx.job_id || "") : (optLastJobId || optJobId || payload.job_id || "");
  wrap.innerHTML = '<p class="hint">Grafik hazırlanıyor…</p>';
  if (stats) stats.innerHTML = "";
  if (title) title.textContent = `${symbol || "Set"} — strateji grafiği`;
  if (meta) meta.textContent = "Sermaye eğrisi ve aylık kâr/zarar yükleniyor…";
  if (typeof dialog.showModal === "function") dialog.showModal();
  else dialog.setAttribute("open", "");
  try {
    const strat = selectedOptStrategy();
    const res = await apiFetch("/api/optimize/chart", {
      method: "POST",
      body: JSON.stringify({
        symbol,
        market: ctx.market || payload.market || optMarketValue(),
        timeframe,
        period,
        job_id: jobId,
        strategy: params.strategy || strat.al_source || "bias",
        pine_script_id: optLastPayload?.pine_script_id || strat.pine_script_id || null,
        params,
      }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || "Grafik alınamadı");
    if (title) title.textContent = `${data.symbol || symbol || ""} — strateji grafiği`;
    if (meta) {
      meta.textContent = `${data.timeframe || ""} · ${optChartDate(data.from)} – ${optChartDate(data.to)} · ${data.bars || 0} bar · ${data.metrics?.trades || 0} işlem`;
    }
    if (stats) stats.innerHTML = renderOptChartStats(data);
    wrap.innerHTML = renderOptChartSvg(data);
  } catch (err) {
    wrap.innerHTML = `<p class="hint">${optEsc(err.message || "Grafik yüklenemedi.")}</p>`;
  }
}

function syncOptExportButtons(count) {
  const n = Number(count);
  const on = Number.isFinite(n) ? n > 0 : (optLastPayload?.results || []).length > 0;
  ["#btnOptExportCsv", "#btnOptExportXml"].forEach((id) => {
    const el = document.querySelector(id);
    if (el) el.disabled = !on;
  });
}

function optExportRows() {
  const all = optLastPayload?.results || [];
  const filtered = sortOptRows(filterOptRows(all));
  return filtered.length ? filtered : all;
}

function optExportFilename(ext) {
  const p = optLastPayload || {};
  const sym = String(p.symbol || "bias").replace(/[^\w.-]+/g, "_");
  const tf = String(p.timeframe || "").replace(/[^\w]+/g, "");
  const day = new Date().toISOString().slice(0, 10);
  const bits = ["bias-tester", sym, tf, day].filter(Boolean);
  return `${bits.join("-")}.${ext}`;
}

function optCsvCell(value) {
  const s = String(value ?? "");
  if (/[",\r\n]/.test(s)) return `"${s.replace(/"/g, '""')}"`;
  return s;
}

function optXmlEsc(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&apos;");
}

function optDownloadText(filename, text, mime) {
  const blob = new Blob([text], { type: mime });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.rel = "noopener";
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

function optRowExportFields(row) {
  const p = row.params || {};
  const meta = optLastPayload || {};
  return {
    symbol: meta.symbol || "",
    timeframe: meta.timeframe || "",
    period: meta.period || "",
    rank: row.rank ?? "",
    tag: row.tag || "",
    passed: row.passed ? "evet" : "hayir",
    win_rate: row.win_rate ?? "",
    profit_factor: row.profit_factor ?? "",
    net_profit_pct: row.net_profit_pct ?? "",
    max_drawdown: row.max_drawdown ?? "",
    trades: row.trades ?? "",
    ha_len: p.ha_len ?? "",
    ha_len2: p.ha_len2 ?? "",
    osc_len: p.osc_len ?? "",
    ha_htf: p.ha_htf || "chart",
    exit_mode: p.exitMode || "",
    rr_mult: p.exitMode === "Percent" || p.exitMode === "Points" ? "" : (p.rrMult ?? ""),
    swing_bars: p.exitMode === "Percent" || p.exitMode === "Points" ? "" : (p.swingBars ?? ""),
    // Swing RR ignores %/Points; still export 0 so TV leftovers (3.7/2.4 etc.) get zeroed when copying.
    tp_pct: p.exitMode === "Percent" || p.exitMode === "Points" ? (p.tp_pct ?? "") : 0,
    sl_pct: p.exitMode === "Percent" || p.exitMode === "Points" ? (p.sl_pct ?? "") : 0,
    reverse_exit: p.reverse_exit ? "acik" : "kapali",
    require_bar: p.require_bar ? "acik" : "kapali",
    max_same: p.maxSame ?? "",
  };
}

const OPT_EXPORT_COLS = [
  ["symbol", "sembol"],
  ["timeframe", "periyot"],
  ["period", "veri_suresi"],
  ["rank", "sira"],
  ["tag", "etiket"],
  ["passed", "esik_gecti"],
  ["win_rate", "wr"],
  ["profit_factor", "pf"],
  ["net_profit_pct", "kar_pct"],
  ["max_drawdown", "dd_pct"],
  ["trades", "islem"],
  ["ha_len", "ha"],
  ["ha_len2", "smooth"],
  ["osc_len", "osc"],
  ["ha_htf", "htf"],
  ["exit_mode", "cikis"],
  ["rr_mult", "rr"],
  ["swing_bars", "swing"],
  ["tp_pct", "tp_pct"],
  ["sl_pct", "sl_pct"],
  ["reverse_exit", "rev"],
  ["require_bar", "mum"],
  ["max_same", "same"],
];

function buildOptCsv(rows) {
  const header = OPT_EXPORT_COLS.map(([, title]) => optCsvCell(title)).join(",");
  const lines = rows.map((row) => {
    const fields = optRowExportFields(row);
    return OPT_EXPORT_COLS.map(([key]) => optCsvCell(fields[key])).join(",");
  });
  return `\uFEFF${[header, ...lines].join("\r\n")}\r\n`;
}

function buildOptXml(rows) {
  const meta = optLastPayload || {};
  const scanAttrs = [
    ["symbol", meta.symbol],
    ["timeframe", meta.timeframe],
    ["period", meta.period],
    ["bars", meta.bars],
    ["from", meta.from],
    ["to", meta.to],
    ["requestedDays", meta.requested_days],
    ["actualDays", meta.actual_days],
    ["coverageOk", meta.coverage_ok],
    ["coverageNote", meta.coverage_note],
    ["tested", meta.tested],
    ["passed", meta.passed],
    ["gridSize", meta.grid_size],
  ]
    .filter(([, v]) => v != null && v !== "")
    .map(([k, v]) => `${k}="${optXmlEsc(v)}"`)
    .join(" ");
  const root = scanAttrs ? `<biasScan ${scanAttrs}>` : "<biasScan>";
  const body = rows
    .map((row) => {
      const fields = optRowExportFields(row);
      const cells = OPT_EXPORT_COLS.map(([key, title]) => `    <${title}>${optXmlEsc(fields[key])}</${title}>`).join("\n");
      return `  <row>\n${cells}\n  </row>`;
    })
    .join("\n");
  return `<?xml version="1.0" encoding="UTF-8"?>\n${root}\n${body}\n</biasScan>\n`;
}

function exportOptResults(kind) {
  const rows = optExportRows();
  if (!rows.length) {
    optStatus("Kaydedilecek sonuç yok.", "error");
    return;
  }
  const xml = kind === "xml";
  const filename = optExportFilename(xml ? "xml" : "csv");
  const text = xml ? buildOptXml(rows) : buildOptCsv(rows);
  const mime = xml ? "application/xml;charset=utf-8" : "text/csv;charset=utf-8";
  optDownloadText(filename, text, mime);
  optStatus(`${rows.length} satır ${xml ? "XML" : "CSV"} olarak indirildi.`, "ok");
}

function onOptSortClick(ev) {
  const btn = ev.target.closest("[data-opt-sort]");
  if (!btn) return;
  const key = btn.getAttribute("data-opt-sort");
  if (!key) return;
  if (optSort.key === key) {
    optSort.dir = optSort.dir === "asc" ? "desc" : "asc";
  } else {
    optSort = { key, dir: OPT_SORT_DESC_DEFAULT.has(key) ? "desc" : "asc" };
  }
  syncOptSortHeaders();
  paintOptTable();
}

function optRange(base, fallback) {
  return {
    start: optNum(`#${base}From`, fallback[0]),
    step: optNum(`#${base}Step`, fallback[1]),
    stop: optNum(`#${base}To`, fallback[2]),
  };
}

function setOptRange(base, start, step, stop) {
  const fromEl = document.querySelector(`#${base}From`);
  const stepEl = document.querySelector(`#${base}Step`);
  const toEl = document.querySelector(`#${base}To`);
  if (fromEl) fromEl.value = start;
  if (stepEl) stepEl.value = step;
  if (toEl) toEl.value = stop;
}

function applyOptRange(base, spec, fallback) {
  if (spec && typeof spec === "object" && !Array.isArray(spec)) {
    setOptRange(base, spec.start ?? fallback[0], spec.step ?? fallback[1], spec.stop ?? fallback[2]);
    return;
  }
  setOptRange(base, fallback[0], fallback[1], fallback[2]);
}

function selectedOptStrategy() {
  const key = document.querySelector("#optStrategy")?.value || "bias";
  const row = optStrategies.find((s) => String(s.key) === String(key));
  return row || { key: "bias", pine_script_id: null, al_source: "market_bias", name: "Market Bias (built-in)" };
}

function isAlmaIuStrategy() {
  const row = selectedOptStrategy();
  return row.al_source === "alma_iu" || String(row.key || "").startsWith("pine:");
}

function isPineTesterStrategy() {
  const row = selectedOptStrategy();
  if (row.al_source === "market_bias" && !row.pine_script_id) return false;
  return !!row.pine_script_id || row.al_source === "alma_iu" || String(row.key || "").startsWith("pine:");
}

function isOptPineMode() {
  const row = selectedOptStrategy();
  return isPineTesterStrategy() && row.al_source !== "market_bias";
}

function isAlmaOptPayload(payload = optLastPayload) {
  if (!payload) return false;
  return (
    payload.strategy === "alma_iu" ||
    payload.sampling === "alma_iu" ||
    !!payload.pine_script_id
  );
}

function pineDefaultNum(p) {
  const raw = p.value ?? p.default ?? 0;
  const n = Number(raw);
  return Number.isFinite(n) ? n : 0;
}

function pineDefaultStep(p) {
  if (p.step !== undefined && p.step !== null && p.step !== "") return Number(p.step);
  return p.type === "float" ? 0.1 : 1;
}

function parseSessionMinutes(text) {
  const m = String(text || "").trim().match(/^(\d{2})(\d{2})-(\d{2})(\d{2})$/);
  if (!m) return { start: 0, end: 60 };
  return {
    start: Number(m[1]) * 60 + Number(m[2]),
    end: Number(m[3]) * 60 + Number(m[4]),
  };
}

function minutesToClock(mins) {
  const m = ((Number(mins) % 1440) + 1440) % 1440;
  const hh = String(Math.floor(m / 60)).padStart(2, "0");
  const mm = String(m % 60).padStart(2, "0");
  return `${hh}:${mm}`;
}

function clockToMinutes(text) {
  const m = String(text || "").trim().match(/^(\d{1,2}):(\d{2})$/);
  if (!m) return 0;
  const hh = Math.max(0, Math.min(23, Number(m[1])));
  const mm = Math.max(0, Math.min(59, Number(m[2])));
  return hh * 60 + mm;
}

function renderOptPineSessionField(p, checked) {
  const label = optEsc(p.label || p.name);
  const { start, end } = parseSessionMinutes(p.value ?? p.default ?? "0000-0800");
  const startClock = minutesToClock(start);
  const endClock = minutesToClock(end);
  return `<div class="field opt-pine-session" data-opt-pine="${optEsc(p.name)}" data-opt-pine-type="session">
    <label class="opt-field-head"><input type="checkbox" class="opt-pine-enable"${checked} /><span>${label}</span></label>
    <div class="opt-session-block">
      <div class="opt-session-line" role="group" aria-label="${label} başlangıç">
        <div class="opt-session-caption">Başlangıç saati</div>
        <div class="opt-range-row">
          <label><span>İlk</span><input type="time" class="opt-pine-start-from" value="${startClock}" step="60" /></label>
          <label><span>Adım (dk)</span><input type="number" class="opt-pine-start-step" value="15" min="1" max="240" step="1" inputmode="numeric" /></label>
          <label><span>Son</span><input type="time" class="opt-pine-start-to" value="${startClock}" step="60" /></label>
        </div>
      </div>
      <div class="opt-session-line" role="group" aria-label="${label} bitiş">
        <div class="opt-session-caption">Bitiş saati</div>
        <div class="opt-range-row">
          <label><span>İlk</span><input type="time" class="opt-pine-end-from" value="${endClock}" step="60" /></label>
          <label><span>Adım (dk)</span><input type="number" class="opt-pine-end-step" value="15" min="1" max="240" step="1" inputmode="numeric" /></label>
          <label><span>Son</span><input type="time" class="opt-pine-end-to" value="${endClock}" step="60" /></label>
        </div>
      </div>
      <p class="hint">Örnek: başlangıç 04:15 → 07:00, adım 15 dk. Kutu açıkken başlangıç×bitiş saat kombinasyonları taranır.</p>
    </div>
  </div>`;
}

function renderOptPineGrid(parameters) {
  const host = document.querySelector("#optPineGrid");
  if (!host) return;
  optPineParams = parameters || [];
  if (!optPineParams.length) {
    host.innerHTML = '<p class="hint">Bu script için taranabilir girdi bulunamadı.</p>';
    return;
  }
  const groups = [];
  const byGroup = new Map();
  optPineParams.forEach((p) => {
    const g = p.group || "General";
    if (!byGroup.has(g)) {
      byGroup.set(g, []);
      groups.push(g);
    }
    byGroup.get(g).push(p);
  });
  host.innerHTML = groups
    .map((group) => {
      const rows = byGroup
        .get(group)
        .map((p) => {
          const checked = OPT_PINE_DEFAULT_SCAN.has(p.name) ? " checked" : "";
          const label = optEsc(p.label || p.name);
          if (p.type === "session" || ["s1", "s2", "s3"].includes(p.name)) {
            return renderOptPineSessionField(p, checked);
          }
          if (p.type === "bool") {
            const on = p.value === true || p.value === "true";
            return `<div class="field opt-pine-bool-field" data-opt-pine="${optEsc(p.name)}" data-opt-pine-type="bool">
              <label class="opt-field-head"><input type="checkbox" class="opt-pine-enable"${checked} /><span>${label}</span></label>
              <select class="opt-pine-bool">
                <option value="false"${on ? "" : " selected"}>Kapalı</option>
                <option value="true"${on ? " selected" : ""}>Açık</option>
                <option value="both">Açık ve kapalı</option>
              </select>
            </div>`;
          }
          if (p.options?.length) {
            const cur = String(p.value ?? p.default ?? p.options[0]);
            const opts = p.options
              .map((o) => {
                const sel = String(o) === cur ? " selected" : "";
                return `<option value="${optEsc(o)}"${sel}>${optEsc(o)}</option>`;
              })
              .join("");
            const multi = p.options
              .map((o) => {
                const on = String(o) === cur ? " checked" : "";
                return `<label class="opt-filter-check"><input type="checkbox" class="opt-pine-opt" value="${optEsc(o)}"${on} /><span>${optEsc(o)}</span></label>`;
              })
              .join("");
            return `<div class="field" data-opt-pine="${optEsc(p.name)}" data-opt-pine-type="string">
              <label class="opt-field-head"><input type="checkbox" class="opt-pine-enable"${checked} /><span>${label}</span></label>
              <select class="opt-pine-single">${opts}</select>
              <div class="opt-pine-multi" hidden>${multi}</div>
            </div>`;
          }
          if (p.type === "int" || p.type === "float") {
            const v = pineDefaultNum(p);
            const step = pineDefaultStep(p);
            const min = p.min !== undefined ? ` min="${p.min}"` : "";
            const max = p.max !== undefined ? ` max="${p.max}"` : "";
            const stepAttr = ` step="${step}"`;
            return `<div class="field" data-opt-pine="${optEsc(p.name)}" data-opt-pine-type="${optEsc(p.type)}">
              <label class="opt-field-head"><input type="checkbox" class="opt-pine-enable"${checked} /><span>${label}</span></label>
              <div class="opt-range-row" role="group" aria-label="${label}">
                <label><span>Başlangıç</span><input type="number" class="opt-pine-from" value="${v}"${min}${max}${stepAttr} inputmode="decimal" /></label>
                <label><span>Adım</span><input type="number" class="opt-pine-step" value="${step}"${stepAttr} inputmode="decimal" /></label>
                <label><span>Bitiş</span><input type="number" class="opt-pine-to" value="${v}"${min}${max}${stepAttr} inputmode="decimal" /></label>
              </div>
            </div>`;
          }
          const text = optEsc(p.value ?? p.default ?? "");
          return `<div class="field" data-opt-pine="${optEsc(p.name)}" data-opt-pine-type="string">
            <label class="opt-field-head"><input type="checkbox" class="opt-pine-enable" disabled /><span>${label}</span></label>
            <input type="text" class="opt-pine-text" value="${text}" />
          </div>`;
        })
        .join("");
      return `<div class="pine-input-group-title">${optEsc(group)}</div>${rows}`;
    })
    .join("");

  host.querySelectorAll(".opt-pine-enable").forEach((el) => {
    el.addEventListener("change", () => {
      const field = el.closest("[data-opt-pine]");
      const multi = field?.querySelector(".opt-pine-multi");
      const single = field?.querySelector(".opt-pine-single");
      if (multi && single) {
        multi.hidden = !el.checked;
        single.hidden = !!el.checked;
      }
      syncOptGridHint();
    });
  });
}

function collectOptPineParamGrid() {
  const host = document.querySelector("#optPineGrid");
  if (!host) return null;
  const out = {};
  host.querySelectorAll("[data-opt-pine]").forEach((field) => {
    const name = field.getAttribute("data-opt-pine");
    const type = field.getAttribute("data-opt-pine-type") || "float";
    const enabled = !!field.querySelector(".opt-pine-enable")?.checked;
    if (type === "session") {
      out[name] = {
        type: "session",
        enabled,
        start_from: clockToMinutes(field.querySelector(".opt-pine-start-from")?.value || "00:00"),
        start_step: Number(field.querySelector(".opt-pine-start-step")?.value || 15),
        start_to: clockToMinutes(field.querySelector(".opt-pine-start-to")?.value || "00:00"),
        end_from: clockToMinutes(field.querySelector(".opt-pine-end-from")?.value || "08:00"),
        end_step: Number(field.querySelector(".opt-pine-end-step")?.value || 15),
        end_to: clockToMinutes(field.querySelector(".opt-pine-end-to")?.value || "08:00"),
      };
      return;
    }
    if (type === "bool") {
      const mode = field.querySelector(".opt-pine-bool")?.value || "false";
      out[name] = {
        type: "bool",
        enabled: enabled && mode === "both",
        mode: mode === "both" ? "both" : "value",
        value: mode === "true",
      };
      if (mode === "both") out[name].enabled = true;
      return;
    }
    if (type === "string") {
      const single = field.querySelector(".opt-pine-single");
      const text = field.querySelector(".opt-pine-text");
      if (text) {
        out[name] = { type: "string", enabled: false, value: text.value };
        return;
      }
      if (enabled) {
        const vals = [...field.querySelectorAll(".opt-pine-opt:checked")].map((el) => el.value);
        out[name] = {
          type: "string",
          enabled: vals.length > 1,
          value: vals[0] ?? single?.value,
          values: vals.length ? vals : [single?.value].filter((v) => v !== undefined),
        };
      } else {
        out[name] = { type: "string", enabled: false, value: single?.value };
      }
      return;
    }
    const from = Number(field.querySelector(".opt-pine-from")?.value);
    const step = Number(field.querySelector(".opt-pine-step")?.value);
    const to = Number(field.querySelector(".opt-pine-to")?.value);
    out[name] = {
      type,
      enabled,
      start: from,
      step: Number.isFinite(step) && step !== 0 ? step : type === "int" ? 1 : 0.1,
      stop: Number.isFinite(to) ? to : from,
    };
  });
  return out;
}

function collectOptPineReferenceOverrides() {
  const grid = collectOptPineParamGrid() || {};
  const out = {};
  Object.entries(grid).forEach(([name, spec]) => {
    if (OPT_PINE_SKIP_REF.has(name) && spec.type !== "session") return;
    if (spec.type === "bool") out[name] = !!spec.value;
    else if (spec.type === "session") {
      const s = Math.max(0, Math.min(1439, Number(spec.start_from) || 0));
      const e = Math.max(0, Math.min(1439, Number(spec.end_from) || 0));
      const hhmm = (m) => `${String(Math.floor(m / 60)).padStart(2, "0")}${String(m % 60).padStart(2, "0")}`;
      out[name] = `${hhmm(s)}-${hhmm(e)}`;
    } else if (spec.type === "string") out[name] = spec.value;
    else out[name] = spec.start;
  });
  return out;
}

function setOptPanelHidden(el, hide) {
  if (!el) return;
  el.hidden = !!hide;
  el.classList.toggle("opt-panel-hidden", !!hide);
  if (hide) {
    el.style.setProperty("display", "none", "important");
    el.setAttribute("aria-hidden", "true");
  } else {
    el.style.removeProperty("display");
    el.removeAttribute("aria-hidden");
  }
}

function detachOptBiasGrid() {
  const biasWrap = document.querySelector("#optBiasGridWrap");
  if (!biasWrap || !biasWrap.isConnected) return;
  optBiasMount = {
    node: biasWrap,
    parent: biasWrap.parentNode,
    next: biasWrap.nextSibling,
  };
  // Remove from DOM so it cannot sit under IU Smart Flow visually.
  biasWrap.remove();
}

function restoreOptBiasGrid() {
  if (!optBiasMount?.node || optBiasMount.node.isConnected) return;
  const { node, parent, next } = optBiasMount;
  if (!parent) return;
  parent.insertBefore(node, next);
  optBiasMount = null;
}

function setOptBiasUiVisible(showBias) {
  const pineWrap = document.querySelector("#optPineGridWrap");
  const refWrap = document.querySelector("#optRefWrap");
  // Pine/ALMA: detach Bias grid entirely. CSS-only hide kept failing in production.
  if (showBias) {
    restoreOptBiasGrid();
    const biasWrap = document.querySelector("#optBiasGridWrap");
    setOptPanelHidden(pineWrap, true);
    setOptPanelHidden(biasWrap, false);
    setOptPanelHidden(refWrap, false);
  } else {
    detachOptBiasGrid();
    setOptPanelHidden(pineWrap, false);
    setOptPanelHidden(refWrap, true);
  }
}

async function loadOptPineParamsForStrategy() {
  const strat = selectedOptStrategy();
  const pineId = strat.pine_script_id;
  const pineMode = isOptPineMode() && !!pineId;
  if (!pineMode) {
    setOptBiasUiVisible(true);
    optPineParams = [];
    const host = document.querySelector("#optPineGrid");
    if (host) host.innerHTML = "";
    return;
  }
  setOptBiasUiVisible(false);
  try {
    const res = await apiFetch(`/api/optimize/strategies/${pineId}/params`);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || "Pine girdileri alınamadı");
    renderOptPineGrid(data.parameters || []);
  } catch (err) {
    const host = document.querySelector("#optPineGrid");
    if (host) host.innerHTML = `<p class="hint">${optEsc(err.message || "Pine girdileri yüklenemedi")}</p>`;
  } finally {
    // Re-assert after async paint — Bias wrap must not reappear under IU groups.
    setOptBiasUiVisible(false);
  }
}

function syncOptStrategyUi() {
  const pineMode = isOptPineMode();
  // Hide Bias axes immediately so they never flash/stay visible while Pine loads.
  setOptBiasUiVisible(!pineMode);
  const gridHint = document.querySelector("#optGridSectionHint");
  if (gridHint) {
    gridHint.textContent = pineMode
      ? "ALMA_IU Pine girdileri: kutusu açık olanlar taranır. Session saatleri HH:MM; yalnız adım dakika (örn. 04:15→07:00 adım 15)."
      : "Taranacak aralıkları burada değiştirin: kutu açıkken Başlangıç → Adım → Bitiş taranır. Kapalıysa yalnız başlangıç değeri kullanılır.";
  }
  if (!pineMode) syncOptExitFields();
  loadOptPineParamsForStrategy().then(() => {
    if (isOptPineMode()) setOptBiasUiVisible(false);
    syncOptGridHint();
  });
  if (!pineMode) syncOptAxisUi();
}

async function loadOptStrategies() {
  const sel = document.querySelector("#optStrategy");
  if (!sel) return;
  const current = sel.value || "bias";
  try {
    const res = await apiFetch("/api/optimize/strategies");
    const data = await res.json().catch(() => ({}));
    optStrategies = data.strategies || [];
  } catch {
    optStrategies = [{ key: "bias", pine_script_id: null, name: "Market Bias (built-in)", al_source: "market_bias" }];
  }
  if (!optStrategies.length) {
    optStrategies = [{ key: "bias", pine_script_id: null, name: "Market Bias (built-in)", al_source: "market_bias" }];
  }
  sel.innerHTML = optStrategies
    .map((s) => `<option value="${optEsc(s.key)}">${optEsc(s.name)}</option>`)
    .join("");
  if (optStrategies.some((s) => String(s.key) === String(current))) sel.value = current;
  else sel.value = optStrategies[0]?.key || "bias";
  syncOptStrategyUi();
}

function collectOptBody() {
  const strat = selectedOptStrategy();
  const pineMode = isOptPineMode();
  const pineGrid = pineMode ? collectOptPineParamGrid() : null;
  const isAlma = pineMode && strat.al_source === "alma_iu";
  const body = {
    symbol: optCsv("#optSymbol"),
    market: optMarketValue(),
    timeframe: document.querySelector("#optTimeframe")?.value || "15m",
    period: document.querySelector("#optPeriod")?.value || "60d",
    mode: document.querySelector("#optMode")?.value || "quick",
    side: document.querySelector("#optSide")?.value || "both",
    strategy: isAlma ? "alma_iu" : pineMode ? String(strat.al_source || "alma_iu") : "bias",
    pine_script_id: pineMode ? strat.pine_script_id || null : null,
    pine_param_grid: pineGrid,
    max_combos: Math.max(20, Math.min(OPT_MAX_COMBOS, Math.round(optNum("#optMaxCombos", OPT_MAX_COMBOS)))),
    scan_all: !!document.querySelector("#optScanAll")?.checked,
    min_win_rate: optNum("#optMinWinRate", 45),
    max_drawdown: optNum("#optMaxDd", 18),
    min_profit_factor: optNum("#optMinPf", 1.3),
    min_profit: optNum("#optMinProfit", 8),
    min_trades: Math.round(optNum("#optMinTrades", 10)),
  };
  if (pineMode) {
    // ALMA/Pine: never send Bias axes — scan only pine_param_grid.
    body.optimize = {};
    body.reference = {
      enabled: true,
      pine_overrides: collectOptPineReferenceOverrides(),
    };
    return body;
  }
  body.ha_len = optRange("optHaLen", [48, 16, 80]);
  body.ha_len2 = optRange("optHaLen2", [72, 24, 96]);
  body.osc_len = optRange("optOscLen", [7, 4, 11]);
  body.ha_htf = optRange("optHaHtf", [30, 15, 30]);
  body.exit_mode = document.querySelector("#optExitMode")?.value || "Swing RR";
  body.rr_mult = optRange("optRr", [1.2, 0.4, 2]);
  body.swing_bars = optRange("optSwing", [8, 3, 11]);
  body.tp_pct = optRange("optTpPct", [1.5, 0.5, 2.5]);
  body.sl_pct = optRange("optSlPct", [0.8, 0.35, 1.5]);
  body.max_same = optRange("optMaxSame", [1, 1, 2]);
  body.reverse_exit = document.querySelector("#optReverse")?.value || "true";
  body.require_bar = document.querySelector("#optRequireBar")?.value || "false";
  body.optimize = collectOptFlags();
  body.reference = collectOptReference();
  return body;
}

function collectOptReference() {
  return {
    enabled: !!document.querySelector("#optRefOn")?.checked,
    ha_len: Math.round(optNum("#optRefHaLen", 100)),
    ha_len2: Math.round(optNum("#optRefHaLen2", 100)),
    osc_len: Math.round(optNum("#optRefOscLen", 7)),
    ha_htf: String(Math.round(optNum("#optRefHaHtf", 30))),
    exit_mode: document.querySelector("#optRefExitMode")?.value || "Swing RR",
    rr_mult: optNum("#optRefRr", 1),
    swing_bars: Math.round(optNum("#optRefSwing", 4)),
    tp_pct: optNum("#optRefTpPct", 2),
    sl_pct: optNum("#optRefSlPct", 1),
    max_same: Math.round(optNum("#optRefMaxSame", 2)),
    reverse_exit: document.querySelector("#optRefReverse")?.value || "true",
    require_bar: document.querySelector("#optRefRequireBar")?.value || "false",
  };
}

function fillOptRefFromGrid() {
  const set = (id, val) => {
    const el = document.querySelector(id);
    if (el && val !== undefined && val !== null && val !== "") el.value = val;
  };
  set("#optRefHaLen", document.querySelector("#optHaLenFrom")?.value);
  set("#optRefHaLen2", document.querySelector("#optHaLen2From")?.value);
  set("#optRefOscLen", document.querySelector("#optOscLenFrom")?.value);
  set("#optRefHaHtf", document.querySelector("#optHaHtfFrom")?.value);
  const exitRaw = document.querySelector("#optExitMode")?.value || "Swing RR";
  set(
    "#optRefExitMode",
    exitRaw.includes("Points") && !exitRaw.includes("Swing") && !exitRaw.includes("Percent")
      ? "Points"
      : exitRaw.includes("Percent") && !exitRaw.includes("Swing")
        ? "Percent"
        : "Swing RR",
  );
  set("#optRefRr", document.querySelector("#optRrFrom")?.value);
  set("#optRefSwing", document.querySelector("#optSwingFrom")?.value);
  set("#optRefTpPct", document.querySelector("#optTpPctFrom")?.value);
  set("#optRefSlPct", document.querySelector("#optSlPctFrom")?.value);
  set("#optRefMaxSame", document.querySelector("#optMaxSameFrom")?.value);
  const rev = (document.querySelector("#optReverse")?.value || "true").split(",")[0].trim();
  const mum = (document.querySelector("#optRequireBar")?.value || "false").split(",")[0].trim();
  set("#optRefReverse", rev);
  set("#optRefRequireBar", mum);
}

function syncOptPeriodHint() {
  const hint = document.querySelector("#optPeriodHint");
  if (!hint) return;
  const tf = document.querySelector("#optTimeframe")?.value || "15m";
  const period = document.querySelector("#optPeriod")?.value || "60d";
  let extra = "TradingView’deki kendi setinizi yazın; tarama onu her zaman dener ve tabloda Ref olarak işaretler.";
  if ((period === "13mo" || period === "2y") && (tf === "15m" || tf === "5m")) {
    extra += ` ${tf} için TV oturumu genelde 13 ay vermez (çoğu VIOP ~6–8 ay); parça indirme yapılır, kısa gelirse sonuçta kırmızı uyarı çıkar. 13 ay için 30m seçin.`;
  } else if (period === "13mo" || period === "2y") {
    extra += " Uzun süre parça parça indirilir; gelen from/to satırını kontrol edin.";
  }
  if (["3m", "7m", "10m"].includes(tf)) {
    extra += ` ${tf} mumları 1 dk veya 5 dk kaynaktan üretilir; kaynak geçmişi kısa olabilir, gelen from/to satırını kontrol edin.`;
  }
  hint.textContent = extra;
}

function applyOptConfig(cfg) {
  if (!cfg || typeof cfg !== "object") return;
  const set = (id, val) => {
    const el = document.querySelector(id);
    if (el && val !== undefined && val !== null && val !== "") el.value = val;
  };
  const sym = String(cfg.symbol || "").toUpperCase();
  const mkt = String(cfg.market || "").toLowerCase();
  if (["viop", "fx", "bist", "nasdaq"].includes(mkt)) set("#optMarket", mkt);
  else if (optAllContracts.some((r) => r.market === "fx" && r.contract === sym)) set("#optMarket", "fx");
  else if (optAllContracts.some((r) => r.market === "nasdaq" && r.contract === sym)) set("#optMarket", "nasdaq");
  else if (optAllContracts.some((r) => r.market === "bist" && r.contract === sym)) set("#optMarket", "bist");
  else if (sym.endsWith("1!")) set("#optMarket", "viop");
  else if (cfg.symbol) set("#optMarket", "viop");
  renderOptSymbolList();
  set("#optSymbol", cfg.symbol);
  set("#optTimeframe", cfg.timeframe);
  set("#optPeriod", cfg.period);
  set("#optMode", cfg.mode);
  set("#optSide", cfg.side);
  if (cfg.pine_script_id) {
    const key = `pine:${cfg.pine_script_id}`;
    if (optStrategies.some((s) => String(s.key) === key)) set("#optStrategy", key);
  } else if (cfg.strategy === "bias" || !cfg.strategy) {
    set("#optStrategy", "bias");
  }
  set("#optMaxCombos", cfg.max_combos);
  if (document.querySelector("#optScanAll") && cfg.scan_all !== undefined) {
    document.querySelector("#optScanAll").checked = !!cfg.scan_all;
  }
  set("#optMinWinRate", cfg.min_win_rate);
  set("#optMaxDd", cfg.max_drawdown);
  set("#optMinPf", cfg.min_profit_factor);
  set("#optMinProfit", cfg.min_profit);
  set("#optMinTrades", cfg.min_trades);
  // Bias inputs may be detached while ALMA UI is active — restore before writing.
  restoreOptBiasGrid();
  applyOptRange("optHaLen", cfg.ha_len, [48, 16, 80]);
  applyOptRange("optHaLen2", cfg.ha_len2, [72, 24, 96]);
  applyOptRange("optOscLen", cfg.osc_len, [7, 4, 11]);
  applyOptRange("optHaHtf", cfg.ha_htf, [30, 15, 30]);
  applyOptRange("optRr", cfg.rr_mult, [1.2, 0.4, 2]);
  applyOptRange("optSwing", cfg.swing_bars, [8, 3, 11]);
  applyOptRange("optTpPct", cfg.tp_pct, [1.5, 0.5, 2.5]);
  applyOptRange("optSlPct", cfg.sl_pct, [0.8, 0.35, 1.5]);
  applyOptRange("optMaxSame", cfg.max_same, [1, 1, 2]);
  set("#optExitMode", cfg.exit_mode);
  set("#optReverse", cfg.reverse_exit);
  set("#optRequireBar", cfg.require_bar);
  applyOptFlags(cfg.optimize);
  if (cfg.reference && typeof cfg.reference === "object") {
    const ref = cfg.reference;
    const on = document.querySelector("#optRefOn");
    if (on && "enabled" in ref) on.checked = !!ref.enabled;
    set("#optRefHaLen", ref.ha_len);
    set("#optRefHaLen2", ref.ha_len2);
    set("#optRefOscLen", ref.osc_len);
    set("#optRefHaHtf", ref.ha_htf);
    set("#optRefExitMode", ref.exit_mode);
    set("#optRefRr", ref.rr_mult);
    set("#optRefSwing", ref.swing_bars);
    set("#optRefTpPct", ref.tp_pct);
    set("#optRefSlPct", ref.sl_pct);
    set("#optRefMaxSame", ref.max_same);
    set("#optRefReverse", ref.reverse_exit === false || ref.reverse_exit === "false" ? "false" : "true");
    set("#optRefRequireBar", ref.require_bar === true || ref.require_bar === "true" ? "true" : "false");
  }
  syncOptStrategyUi();
  syncOptPeriodHint();
  syncOptGridHint();
}

function finishOptJob(job) {
  hideOptProgress();
  setOptRunState(false);
  optJobId = null;
  if (job.status === "error") {
    optStatus(job.error || job.message || "Tarama hata verdi", "error");
    return;
  }
  const payload = job.result || {};
  const tested = payload.tested ?? 0;
  const passed = payload.passed ?? 0;
  const space = payload.grid_size || 0;
  if (job.status === "cancelled") {
    if (payload.results?.length) {
      renderOptResults(payload);
      optStatus(`Tarama durduruldu. ${tested} set denendi.`, "ok");
      loadOptHistory();
    } else {
      optStatus("Tarama durduruldu.", "error");
    }
    return;
  }
  renderOptResults(payload);
  loadOptHistory();
  let msg = passed
    ? `${passed} set eşikleri geçti.`
    : "Eşik geçen set yok; tabloda en yakın sonuçlar var.";
  if (payload.coverage_ok === false && payload.coverage_note) {
    msg = `${msg} ${payload.coverage_note}`;
  }
  if (!passed && space > tested) {
    msg = `Eşik geçen set yok. ${tested} örnek, ${Number(space).toLocaleString("tr-TR")} olası — ızgarayı daraltın veya optimize edilmeyen eksenleri kapatın.`;
  }
  optStatus(msg, passed ? "ok" : "error");
}

async function pollOptJob(jobId) {
  const stRes = await apiFetch(`/api/optimize/jobs/${jobId}`);
  const job = await stRes.json();
  if (!stRes.ok) throw new Error(job.detail || "Durum alınamadı");
  setOptProgress(job.progress ?? 0, job.message || "Çalışıyor…");
  if (job.status === "running") {
    if (job.phase === "cancelling") {
      optStatus("Durduruluyor…");
    } else if (job.phase === "downloading") {
      optStatus(job.message || "Veri indiriliyor…");
    } else {
      const passed = job.result?.passed ?? 0;
      const detail = job.result?.scan_detail || formatOptSearchPlan(optSearchPlan);
      const passBit = passed ? ` · ${passed} eşik geçti` : "";
      optStatus(detail ? `Tarama devam ediyor… ${detail}${passBit}` : `Tarama devam ediyor…${passBit}`);
    }
    if (job.result?.results?.length || job.result?.scan_detail) {
      renderOptResults(job.result, true);
    }
    optPollTimer = setTimeout(() => {
      pollOptJob(jobId).catch((err) => {
        optStatus(err.message, "error");
        hideOptProgress();
        setOptRunState(false);
        optJobId = null;
      });
    }, 900);
    return;
  }
  finishOptJob(job);
}

async function stopOptRun() {
  if (!optJobId) return;
  document.querySelectorAll(".btn-opt-stop").forEach((btn) => {
    btn.disabled = true;
  });
  optStatus("Durduruluyor…");
  try {
    const res = await apiFetch(`/api/optimize/jobs/${optJobId}/stop`, { method: "POST" });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || "Durdurulamadı");
    setOptProgress(data.progress ?? 0, data.message || "Durduruluyor…");
  } catch (err) {
    optStatus(err.message || "Durdurulamadı", "error");
    document.querySelectorAll(".btn-opt-stop").forEach((btn) => {
      btn.disabled = false;
    });
  }
}

async function startOptRun(e) {
  e.preventDefault();
  if (optPollTimer) {
    clearTimeout(optPollTimer);
    optPollTimer = null;
  }
  const body = collectOptBody();
  if (!body.symbol) {
    optStatus("Sembol gerekli.", "error");
    return;
  }
  const space = estimateOptGridSize();
  if (body.scan_all && space > OPT_MAX_COMBOS) {
    const ok = confirm(
      `Izgara ${Number(space).toLocaleString("tr-TR")} set. Tamamını tara ${OPT_MAX_COMBOS.toLocaleString("tr-TR")}’den fazla — saatler veya bir gün sürebilir. Yine de başlatılsın mı?`,
    );
    if (!ok) return;
  }
  setOptRunState(true);
  optJobId = null;
  optLastPayload = { results: [], partial: true };
  paintOptTable();
  const planText = formatOptSearchPlan(optSearchPlan);
  optStatus(planText || "Tarama başlatılıyor…");
  if (optSearchPlan?.mode === "refine") {
    setOptProgress(2, `Tur 1/${optSearchPlan.tours} keşif HA×smooth tam + Sobol diğer`);
  } else if (optSearchPlan?.mode === "alma_iu") {
    const axes = optSearchPlan.axes || [];
    const axisBit = axes.length ? `${axes.length} eksen` : "tek set";
    setOptProgress(2, `ALMA_IU Pine ızgarası (${axisBit}) · başlatılıyor…`);
  } else {
    setOptProgress(2, "Başlatılıyor…");
  }
  try {
    const res = await apiFetch("/api/optimize/bias", {
      method: "POST",
      body: JSON.stringify(body),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.detail || "Başlatılamadı");
    }
    optJobId = data.job_id;
    optLastJobId = data.job_id;
    await pollOptJob(data.job_id);
  } catch (err) {
    hideOptProgress();
    setOptRunState(false);
    optJobId = null;
    optStatus(err.message || "Hata", "error");
  }
}

function optMarketValue() {
  return document.querySelector("#optMarket")?.value || "viop";
}

function renderOptSymbolList() {
  const list = document.querySelector("#optSymbolList");
  const symbol = document.querySelector("#optSymbol");
  const market = optMarketValue();
  const rows = optAllContracts.filter((r) => (r.market || "viop") === market);
  if (list) {
    list.innerHTML = rows
      .map((r) => {
        const label =
          r.tv_symbol && (market === "fx" || market === "nasdaq" || market === "bist")
            ? r.tv_symbol
            : `${r.ticker} ${r.name || ""}`;
        return `<option value="${optEsc(r.contract)}">${optEsc(label)}</option>`;
      })
      .join("");
  }
  if (symbol) {
    const typed = String(symbol.value || "").trim().toUpperCase();
    const ok = rows.some((r) => r.contract === typed);
    // Keep a free-typed ticker (e.g. MRVL) when Piyasa already matches; only
    // reset empty / clearly invalid values after a market switch.
    if (!ok && !typed) symbol.value = rows[0]?.contract || "";
    else if (!ok && typed && rows.length && market === "viop" && !typed.endsWith("1!")) {
      // switching away from cash ticker on VIOP list — prefer first contract
      if (!/^[A-Z]{1,5}$/.test(typed)) symbol.value = rows[0]?.contract || typed;
    }
    symbol.placeholder =
      market === "fx"
        ? "XAUUSD / EURUSD"
        : market === "bist"
          ? "THYAO / GARAN"
          : market === "nasdaq"
            ? "AAPL / MSFT / MRVL"
            : "AKBNK1!";
  }
}

async function loadOptContracts() {
  if (optContractsLoaded) return;
  const hint = document.querySelector("#optTvHint");
  try {
    const res = await apiFetch("/api/optimize/contracts");
    const data = await res.json();
    optAllContracts = data.contracts || [];
    renderOptSymbolList();
    if (hint) {
      const bits = [];
      if (data.fx_count) bits.push(`FX ${data.fx_count}`);
      if (data.bist_count) bits.push(`BIST ${data.bist_count}`);
      if (data.nasdaq_count) bits.push(`NASDAQ ${data.nasdaq_count}`);
      const extra = bits.length ? ` · ${bits.join(" · ")}` : "";
      hint.textContent = data.tv_auth
        ? `TradingView oturumu tanımlı — VIOP / Hisse / FX${extra} session üzerinden çekilecek.`
        : "TradingView sessionid / sessionid_sign .env içinde yok; tester çalışmaz.";
    }
    optContractsLoaded = true;
  } catch (err) {
    if (hint) hint.textContent = err.message || "Kontrat listesi alınamadı.";
  }
}

function renderOptPresets() {
  const sel = document.querySelector("#optPresetSelect");
  if (!sel) return;
  const current = sel.value;
  sel.innerHTML = `<option value="">— Kayıt seç —</option>${optPresets
    .map((p) => {
      const tag = p.symbol || "genel";
      return `<option value="${p.id}">${optEsc(p.name)} (${optEsc(tag)})</option>`;
    })
    .join("")}`;
  if (current && optPresets.some((p) => String(p.id) === current)) sel.value = current;
}

async function loadOptPresets() {
  const thisOnly = document.querySelector("#optPresetThisSymbol")?.checked;
  const symbol = thisOnly ? optCsv("#optSymbol") : "";
  const q = symbol ? `?symbol=${encodeURIComponent(symbol)}` : "";
  try {
    const res = await apiFetch(`/api/optimize/presets${q}`);
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Kayıtlar alınamadı");
    optPresets = data.presets || [];
    renderOptPresets();
  } catch (err) {
    optStatus(err.message || "Kayıt listesi alınamadı", "error");
  }
}

function selectedOptPreset() {
  const id = Number(document.querySelector("#optPresetSelect")?.value);
  if (!id) return null;
  return optPresets.find((p) => p.id === id) || null;
}

async function saveOptPreset() {
  const nameEl = document.querySelector("#optPresetName");
  const name = (nameEl?.value || "").trim();
  if (!name) {
    optStatus("Kayıt için bir ad yazın.", "error");
    nameEl?.focus();
    return;
  }
  const thisOnly = document.querySelector("#optPresetThisSymbol")?.checked;
  const body = {
    name,
    symbol: thisOnly ? optCsv("#optSymbol") : "",
    config: collectOptBody(),
  };
  const existing = selectedOptPreset();
  const sameName = existing && existing.name === name;
  try {
    const res = await apiFetch(sameName ? `/api/optimize/presets/${existing.id}` : "/api/optimize/presets", {
      method: sameName ? "PUT" : "POST",
      body: JSON.stringify(body),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || "Kaydedilemedi");
    optStatus(sameName ? `"${name}" güncellendi.` : `"${name}" kaydedildi.`, "ok");
    await loadOptPresets();
    const sel = document.querySelector("#optPresetSelect");
    if (sel && data.id) sel.value = String(data.id);
  } catch (err) {
    optStatus(err.message || "Kaydedilemedi", "error");
  }
}

function loadSelectedOptPreset() {
  const row = selectedOptPreset();
  if (!row) {
    optStatus("Yüklenecek kayıt seçin.", "error");
    return;
  }
  applyOptConfig(row.config || {});
  const nameEl = document.querySelector("#optPresetName");
  if (nameEl) nameEl.value = row.name || "";
  optStatus(`"${row.name}" yüklendi.`, "ok");
}

async function deleteSelectedOptPreset() {
  const row = selectedOptPreset();
  if (!row) {
    optStatus("Silinecek kayıt seçin.", "error");
    return;
  }
  if (!confirm(`"${row.name}" silinsin mi?`)) return;
  try {
    const res = await apiFetch(`/api/optimize/presets/${row.id}`, { method: "DELETE" });
    if (!res.ok) {
      const data = await res.json().catch(() => ({}));
      throw new Error(data.detail || "Silinemedi");
    }
    optStatus(`"${row.name}" silindi.`, "ok");
    const nameEl = document.querySelector("#optPresetName");
    if (nameEl) nameEl.value = "";
    await loadOptPresets();
  } catch (err) {
    optStatus(err.message || "Silinemedi", "error");
  }
}

function optReviewRunning(run) {
  return !!run && (run.status === "running" || run.status === "cancelling");
}

function optReviewStatus(msg, kind) {
  const el = document.querySelector("#optReviewStatus");
  if (!el) return;
  el.textContent = msg || "";
  el.classList.toggle("ok", kind === "ok");
  el.classList.toggle("error", kind === "error");
}

function fmtOptNum(v, digits) {
  const n = Number(v);
  if (!Number.isFinite(n)) return "—";
  return n.toLocaleString("tr-TR", { maximumFractionDigits: digits ?? 2 });
}

function optReviewParamLine(rec) {
  const p = rec?.params || rec?.pine_overrides || {};
  const exit = p.exitMode || p.exit_mode || "";
  const parts = [
    `HA ${p.ha_len ?? "—"} / ${p.ha_len2 ?? "—"}`,
    `osc ${p.osc_len ?? "—"}`,
    `HTF ${p.ha_htf || "—"}`,
    exit,
  ];
  if (String(exit).toLowerCase().includes("percent")) {
    parts.push(`TP ${p.tp_pct ?? "—"} / SL ${p.sl_pct ?? "—"}`);
  } else {
    parts.push(`RR ${p.rrMult ?? p.rr_mult ?? "—"}`, `swing ${p.swingBars ?? p.swing_bars ?? "—"}`);
  }
  parts.push(`same ${p.maxSame ?? p.max_same ?? "—"}`);
  return parts.filter(Boolean).join(" · ");
}

function optRevMetric(label, value, key, highlights) {
  const text = `${label} ${value}`;
  if ((highlights || []).includes(key)) return `<strong>${optEsc(text)}</strong>`;
  return optEsc(text);
}

function optRevWhy(reasons) {
  return (reasons || [])
    .map((r) => {
      const text = String(r);
      const improved = /^(WR|PF|Kâr|DD)\b/.test(text);
      return improved ? `<strong>${optEsc(text)}</strong>` : optEsc(text);
    })
    .join(" · ");
}

function renderOptReviewRec(rec, item) {
  const hl = rec.highlights || [];
  const why = optRevWhy(rec.reasons);
  const params = rec.pine_overrides || pineOverridesFromRow(rec.params || {});
  const json = optEsc(JSON.stringify(params));
  const cfg = optReviewState?.run?.config || optReviewState?.settings?.config || {};
  const symbol = item?.symbol || "";
  const timeframe = item?.timeframe || cfg.timeframe || "30m";
  const period = item?.period || cfg.period || "13mo";
  return `<div class="opt-rev-rec">
    <div class="opt-rev-rec-top">
      <div class="opt-rev-rec-metrics">${optRevMetric("WR", `${fmtOptNum(rec.win_rate, 1)}%`, "win_rate", hl)} · ${optRevMetric("PF", fmtOptNum(rec.profit_factor, 2), "profit_factor", hl)} · ${optRevMetric("Kâr", `${fmtOptNum(rec.net_profit_pct, 1)}%`, "net_profit_pct", hl)} · ${optRevMetric("DD", `${fmtOptNum(rec.max_drawdown, 1)}%`, "max_drawdown", hl)} · ${optEsc(fmtOptNum(rec.trades, 0))} işlem</div>
      <button type="button" class="btn secondary btn-sm" data-opt-review-chart="${json}" data-symbol="${optEsc(symbol)}" data-timeframe="${optEsc(timeframe)}" data-period="${optEsc(period)}">Grafik</button>
    </div>
    <div class="opt-rev-rec-params">${optEsc(optReviewParamLine(rec))}</div>
    ${why ? `<div class="opt-rev-rec-why">${why}</div>` : ""}
  </div>`;
}

function renderOptReviewPay(item) {
  const recs = item.recommendations || [];
  const extras = item.extras || [];
  const alarm = item.alarm;
  const title = `${item.symbol || ""}${item.name ? ` · ${item.name}` : ""}`;
  const recLabel = alarm ? `${recs.length} revizyon` : `${recs.length} alarm önerisi`;
  const alarmLabel = alarm ? `alarm «${alarm.name || alarm.id}»` : "alarm yok";
  const extraBlock = extras.length
    ? `<details class="opt-rev-extra"><summary>${extras.length} diğer set</summary>${extras.map((r) => renderOptReviewRec(r, item)).join("")}</details>`
    : "";
  const body = item.status === "error"
    ? `<p class="opt-rev-note">${optEsc(item.error || item.note || "Tarama hata verdi")}</p>`
    : `${item.note ? `<p class="opt-rev-note">${optEsc(item.note)}</p>` : ""}${recs.map((r) => renderOptReviewRec(r, item)).join("")}${extraBlock}`;
  return `<article class="opt-rev-pay">
    <div class="opt-rev-pay-head">
      <h3>${optEsc(title)}</h3>
      <span class="opt-rev-pay-meta">${optEsc(recLabel)} · ${optEsc(alarmLabel)}${item.tested ? ` · ${item.tested} set` : ""}</span>
    </div>
    ${body}
  </article>`;
}

function fillOptReviewCfgForm(cfg) {
  const c = cfg || {};
  const setVal = (id, value) => {
    const el = document.querySelector(id);
    if (!el || document.activeElement === el) return;
    el.value = value;
  };
  setVal("#optReviewTf", c.timeframe || "30m");
  setVal("#optReviewPeriod", c.period || "13mo");
  setVal("#optReviewMode", c.mode || "quick");
  setVal("#optReviewSide", c.side || "both");
  setVal("#optReviewMaxCombos", Math.round(Number(c.max_combos) || 500));
  setVal("#optReviewMinWr", c.min_win_rate ?? 45);
  setVal("#optReviewMaxDd", c.max_drawdown ?? 18);
  setVal("#optReviewMinPf", c.min_profit_factor ?? 1.3);
  setVal("#optReviewMinProfit", c.min_profit ?? 8);
  setVal("#optReviewMinTrades", Math.round(Number(c.min_trades) || 10));
  const scanAll = document.querySelector("#optReviewScanAll");
  if (scanAll) scanAll.checked = !!c.scan_all;
  const summary = document.querySelector("#optReviewCfgSummary");
  if (summary) {
    const tf = c.timeframe || "30m";
    const period = c.period || "13mo";
    const mode = c.mode === "full" ? "geniş" : "hızlı";
    const combos = c.scan_all ? "tam ızgara" : `${c.max_combos || 500} combo`;
    summary.textContent = `Kayıtlı: ${tf} · ${period} · ${mode} · ${combos}`;
  }
}

function collectOptReviewCfg() {
  return {
    timeframe: document.querySelector("#optReviewTf")?.value || "30m",
    period: document.querySelector("#optReviewPeriod")?.value || "13mo",
    mode: document.querySelector("#optReviewMode")?.value || "quick",
    side: document.querySelector("#optReviewSide")?.value || "both",
    max_combos: Math.round(optNum("#optReviewMaxCombos", 500)),
    scan_all: !!document.querySelector("#optReviewScanAll")?.checked,
    min_win_rate: optNum("#optReviewMinWr", 45),
    max_drawdown: optNum("#optReviewMaxDd", 18),
    min_profit_factor: optNum("#optReviewMinPf", 1.3),
    min_profit: optNum("#optReviewMinProfit", 8),
    min_trades: Math.round(optNum("#optReviewMinTrades", 10)),
  };
}

function toggleOptReviewCfg(force) {
  const panel = document.querySelector("#optReviewCfg");
  const btn = document.querySelector("#btnOptReviewToggleCfg");
  if (!panel || !btn) return;
  const open = force === undefined ? panel.hidden : !!force;
  panel.hidden = !open;
  btn.setAttribute("aria-expanded", open ? "true" : "false");
  btn.textContent = open ? "Ayarları gizle" : "Ayarları değiştir";
}

function renderOptReview(payload) {
  optReviewState = payload || null;
  const settings = payload?.settings || {};
  const run = payload?.run;
  const weekly = document.querySelector("#optReviewWeekly");
  if (weekly) weekly.checked = !!settings.weekly_enabled;
  const notify = document.querySelector("#optReviewNotifyEmail");
  if (notify) notify.checked = settings.notify_email !== false;
  const notifyTg = document.querySelector("#optReviewNotifyTelegram");
  if (notifyTg) notifyTg.checked = settings.notify_telegram !== false;
  const email = document.querySelector("#optReviewEmail");
  if (email && document.activeElement !== email) {
    email.value = settings.email_to || "veliakman@gmail.com; akbastt@gmail.com";
  }
  const tg = document.querySelector("#optReviewTelegram");
  if (tg && document.activeElement !== tg) tg.value = settings.telegram_to || "";
  fillOptReviewCfgForm(settings.config || run?.config || {});
  const mailHint = document.querySelector("#optReviewMailHint");
  if (mailHint) {
    const smtp = settings.smtp_configured
      ? "SMTP hazır (zamanlanmış tarama ile aynı)."
      : "SMTP yok (.env: SMTP_HOST, SMTP_FROM).";
    const telegram = settings.telegram_configured
      ? "Telegram hazır."
      : "Telegram yok (.env: TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID).";
    mailHint.textContent = `${smtp} ${telegram} Adresleri virgül veya noktalı virgülle ayırın.`;
  }
  const summary = document.querySelector("#optReviewSummary");
  const running = optReviewRunning(run);
  const done = run?.done_count || 0;
  const total = run?.total_count || 0;
  const remaining = run?.remaining_count ?? Math.max(0, total - done);
  const pct = total ? Math.round((done / total) * 100) : 0;
  if (summary) {
    const cfg = settings.config || {};
    const cfgBit = `${cfg.timeframe || "30m"} · ${cfg.period || "13mo"}`;
    if (run?.summary) summary.textContent = `${run.summary} · ayar ${cfgBit}`;
    else if (settings.weekly_enabled) summary.textContent = `Haftalık tarama açık · ${cfgBit} · Cuma 19:00.`;
    else summary.textContent = `Henüz rapor yok. Haftalık tarama kapalı · ayar ${cfgBit}.`;
  }
  const prog = document.querySelector("#optReviewProgress");
  const bar = document.querySelector("#optReviewProgressBar");
  const label = document.querySelector("#optReviewProgressLabel");
  if (prog) prog.hidden = !run || (!running && done === 0);
  if (bar) bar.style.width = `${Math.max(0, Math.min(100, pct))}%`;
  if (label) {
    label.textContent = running && run.current_symbol
      ? `${done}/${total} · ${run.current_symbol} · kalan ${remaining}`
      : `${done}/${total}`;
  }
  const start = document.querySelector("#btnOptReviewStart");
  const stop = document.querySelector("#btnOptReviewStop");
  if (start) start.disabled = running || !!optJobId;
  if (stop) {
    stop.hidden = !running;
    stop.disabled = run?.status === "cancelling";
  }
  const testerStart = document.querySelector("#btnOptRun");
  if (testerStart && running) testerStart.disabled = true;
  else if (testerStart && !optJobId) testerStart.disabled = false;
  const report = document.querySelector("#optReviewReport");
  const symbols = run?.symbols || [];
  if (report) {
    if (!symbols.length) {
      report.innerHTML = running
        ? `<p class="hint">İlk pay taranıyor: ${optEsc(run.current_symbol || "…")}</p>`
        : (document.querySelector("#optReviewPageRoot")
          ? `<p class="hint">Henüz kayıtlı revizyon raporu yok. Tester’dan taramayı başlatın.</p>`
          : "");
    } else {
      const live = running && run.current_symbol
        ? `<p class="hint">Şimdi ${optEsc(run.current_symbol)} · kalan ${remaining} pay</p>`
        : "";
      report.innerHTML = live + symbols.map(renderOptReviewPay).join("");
    }
  }
}

function scheduleOptReviewPoll(run) {
  if (optReviewTimer) {
    clearTimeout(optReviewTimer);
    optReviewTimer = null;
  }
  if (!optReviewRunning(run)) return;
  optReviewTimer = setTimeout(() => {
    loadOptReview().catch(() => {});
  }, 5000);
}

async function loadOptReview() {
  const res = await apiFetch("/api/optimize/review");
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || "Rapor alınamadı");
  renderOptReview(data);
  scheduleOptReviewPoll(data.run);
  return data;
}

async function saveOptReviewMail() {
  const email = document.querySelector("#optReviewEmail")?.value || "";
  const notify = !!document.querySelector("#optReviewNotifyEmail")?.checked;
  const notifyTg = !!document.querySelector("#optReviewNotifyTelegram")?.checked;
  const telegram = document.querySelector("#optReviewTelegram")?.value || "";
  try {
    const res = await apiFetch("/api/optimize/review/settings", {
      method: "PUT",
      body: JSON.stringify({
        email_to: email,
        notify_email: notify,
        notify_telegram: notifyTg,
        telegram_to: telegram,
      }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || "Kanal kaydı başarısız");
    const parts = [];
    if (notify) parts.push(`e-posta ${data.email_to || email}`);
    if (notifyTg) parts.push("Telegram");
    optReviewStatus(parts.length ? `Bitince: ${parts.join(" · ")}` : "Bitince bildirim kapalı.", "ok");
    if (optReviewState) optReviewState.settings = data;
  } catch (err) {
    optReviewStatus(err.message || "Kanal kaydı hatası", "error");
  }
}

async function sendOptReviewMail() {
  optReviewStatus("Rapor gönderiliyor (SMTP / Telegram)…");
  try {
    const res = await apiFetch("/api/optimize/review/email", { method: "POST" });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || "Gönderilemedi");
    const parts = [];
    if (data.email) parts.push("e-posta");
    if (data.telegram) parts.push("Telegram");
    const warn = (data.warnings || []).join(" · ");
    optReviewStatus(
      `${parts.length ? `Gönderildi: ${parts.join(" · ")}` : "Gönderilemedi."}${warn ? ` ${warn}` : ""}`,
      parts.length ? "ok" : "error",
    );
  } catch (err) {
    optReviewStatus(err.message || "Gönderilemedi", "error");
  }
}

async function saveOptReviewWeekly() {
  const on = !!document.querySelector("#optReviewWeekly")?.checked;
  try {
    const res = await apiFetch("/api/optimize/review/settings", {
      method: "PUT",
      body: JSON.stringify({ weekly_enabled: on }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || "Kayıt başarısız");
    optReviewStatus(on ? "Cuma 19:00 tarama açık." : "Haftalık tarama kapalı.", "ok");
    if (optReviewState) optReviewState.settings = data;
    renderOptReview({ ...(optReviewState || {}), settings: data });
  } catch (err) {
    optReviewStatus(err.message || "Kayıt hatası", "error");
  }
}

async function saveOptReviewGrid() {
  const body = collectOptBody();
  delete body.symbol;
  delete body.reference;
  try {
    const res = await apiFetch("/api/optimize/review/settings", {
      method: "PUT",
      body: JSON.stringify({ config: body }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || "Izgara kaydedilemedi");
    optReviewStatus("Haftalık tarama ızgarası kaydedildi (tester formundan).", "ok");
    if (optReviewState) optReviewState.settings = data;
    fillOptReviewCfgForm(data.config || {});
  } catch (err) {
    optReviewStatus(err.message || "Kayıt hatası", "error");
  }
}

async function saveOptReviewCfg() {
  const config = collectOptReviewCfg();
  try {
    const res = await apiFetch("/api/optimize/review/settings", {
      method: "PUT",
      body: JSON.stringify({ config }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || "Cuma ayarları kaydedilemedi");
    const c = data.config || config;
    optReviewStatus(
      `Cuma taraması kaydedildi: ${c.timeframe} · ${c.period} · ${c.mode} · ${c.scan_all ? "tam ızgara" : `${c.max_combos} combo`}.`,
      "ok",
    );
    if (optReviewState) optReviewState.settings = data;
    fillOptReviewCfgForm(c);
    renderOptReview({ ...(optReviewState || {}), settings: data });
  } catch (err) {
    optReviewStatus(err.message || "Kayıt hatası", "error");
  }
}

async function startOptReview() {
  const config = collectOptReviewCfg();
  optReviewStatus(`47 pay taraması başlatılıyor (${config.timeframe} · ${config.period})…`);
  try {
    const res = await apiFetch("/api/optimize/review/start", {
      method: "POST",
      body: JSON.stringify({ config }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || "Başlatılamadı");
    optReviewStatus("Revizyon taraması çalışıyor.", "ok");
    await loadOptReview();
  } catch (err) {
    optReviewStatus(err.message || "Başlatılamadı", "error");
  }
}

async function stopOptReview() {
  try {
    const res = await apiFetch("/api/optimize/review/stop", { method: "POST" });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || "Durdurulamadı");
    optReviewStatus("Durduruluyor…");
    renderOptReview({ ...(optReviewState || {}), run: data });
    scheduleOptReviewPoll(data);
  } catch (err) {
    optReviewStatus(err.message || "Durdurulamadı", "error");
  }
}

function optHistoryStatus(msg, kind) {
  const el = document.querySelector("#optHistoryStatus");
  if (!el) return;
  el.textContent = msg || "";
  el.classList.toggle("ok", kind === "ok");
  el.classList.toggle("error", kind === "error");
}

function fmtOptHistoryDate(iso) {
  if (!iso) return "—";
  const d = new Date(iso.endsWith("Z") || iso.includes("+") ? iso : `${iso}Z`);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString("tr-TR", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function renderOptHistory(rows) {
  const body = document.querySelector("#optHistoryBody");
  if (!body) return;
  if (!rows || !rows.length) {
    body.innerHTML = '<tr class="empty"><td colspan="8">Henüz kayıtlı tester sonucu yok.</td></tr>';
    return;
  }
  body.innerHTML = rows
    .map((r) => {
      const wr = r.best_wr != null ? `%${Number(r.best_wr).toFixed(1)}` : "—";
      const pf = r.best_pf != null ? Number(r.best_pf).toFixed(2) : "—";
      const cancelBit = r.cancelled ? " (durduruldu)" : "";
      return `<tr>
        <td>${optEsc(fmtOptHistoryDate(r.created_at))}</td>
        <td><strong>${optEsc(r.symbol)}</strong></td>
        <td>${optEsc(r.timeframe)}</td>
        <td>${optEsc(r.period)}</td>
        <td>${fmtOptInt(r.passed)} / ${fmtOptInt(r.tested)}${cancelBit}</td>
        <td>${fmtOptInt(r.saved_count)}</td>
        <td>${wr} · PF ${pf}</td>
        <td class="opt-history-actions">
          <button type="button" class="btn secondary btn-sm" data-opt-hist-open="${r.id}">Aç</button>
          <button type="button" class="btn secondary btn-sm" data-opt-hist-del="${r.id}" title="Kaydı sil">Sil</button>
        </td>
      </tr>`;
    })
    .join("");
}

async function loadOptHistory() {
  try {
    const res = await apiFetch("/api/optimize/history");
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || "Geçmiş yüklenemedi");
    renderOptHistory(data.history || []);
  } catch (err) {
    optHistoryStatus(err.message || "Geçmiş yüklenemedi", "error");
  }
}

async function openOptHistory(id) {
  optHistoryStatus("Kayıtlı sonuç yükleniyor…");
  try {
    const res = await apiFetch(`/api/optimize/history/${id}`);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || "Kayıt yüklenemedi");
    const payload = data.payload || {};
    optLastJobId = null;
    renderOptResults(payload);
    optHistoryStatus("");
    optStatus(
      `${payload.symbol || ""} (${payload.timeframe || ""} · ${payload.period || ""}) kayıtlı sonuçları yüklendi (${payload.results?.length || 0} set). Grafik butonuyla grafikleri görebilirsiniz.`,
      "ok",
    );
    document.querySelector("#optResultTitle")?.scrollIntoView({ behavior: "smooth", block: "start" });
  } catch (err) {
    optHistoryStatus(err.message || "Kayıt yüklenemedi", "error");
  }
}

async function deleteOptHistory(id) {
  try {
    const res = await apiFetch(`/api/optimize/history/${id}`, { method: "DELETE" });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || "Silinemedi");
    optHistoryStatus("Kayıt silindi.", "ok");
    await loadOptHistory();
  } catch (err) {
    optHistoryStatus(err.message || "Silinemedi", "error");
  }
}

async function onOptTabShown() {
  await loadOptContracts();
  await loadOptStrategies();
  await loadOptPresets();
  await loadOptHistory();
  syncOptAxisUi();
  try {
    await loadOptReview();
  } catch (err) {
    optReviewStatus(err.message || "Rapor alınamadı", "error");
  }
}

function initOptimize() {
  document.querySelector("#optForm")?.addEventListener("submit", startOptRun);
  document.querySelectorAll(".btn-opt-stop").forEach((btn) => {
    btn.addEventListener("click", stopOptRun);
  });
  document.querySelector("#optExitMode")?.addEventListener("change", syncOptExitFields);
  document.querySelectorAll(".opt-enable").forEach((el) => {
    el.addEventListener("change", syncOptAxisUi);
  });
  document.querySelector(".opt-results-table thead")?.addEventListener("click", onOptSortClick);
  document.querySelector("#btnOptExportCsv")?.addEventListener("click", () => exportOptResults("csv"));
  document.querySelector("#btnOptExportXml")?.addEventListener("click", () => exportOptResults("xml"));
  document.querySelector("#btnOptHistoryReload")?.addEventListener("click", () => {
    optHistoryStatus("");
    loadOptHistory();
  });
  document.querySelector("#optHistoryBody")?.addEventListener("click", (e) => {
    const openBtn = e.target.closest("[data-opt-hist-open]");
    if (openBtn) {
      openOptHistory(openBtn.getAttribute("data-opt-hist-open"));
      return;
    }
    const delBtn = e.target.closest("[data-opt-hist-del]");
    if (delBtn) {
      deleteOptHistory(delBtn.getAttribute("data-opt-hist-del"));
    }
  });
  bindOptChartLightDismiss(document.querySelector("#optChartDialog"));
  document.querySelector("#btnOptRefFromGrid")?.addEventListener("click", fillOptRefFromGrid);
  document.querySelector("#optPeriod")?.addEventListener("change", syncOptPeriodHint);
  document.querySelector("#optTimeframe")?.addEventListener("change", syncOptPeriodHint);
  document.querySelector("#optForm")?.addEventListener("input", syncOptGridHint);
  document.querySelector("#optMaxCombos")?.addEventListener("change", syncOptGridHint);
  document.querySelector("#optScanAll")?.addEventListener("change", syncOptGridHint);
  syncOptPeriodHint();
  syncOptGridHint();
  ["#optFilterPassed", "#optFilterWr", "#optFilterPf", "#optFilterProfit", "#optFilterDd", "#optFilterTrades", "#optFilterText"].forEach((id) => {
    document.querySelector(id)?.addEventListener("input", paintOptTable);
    document.querySelector(id)?.addEventListener("change", paintOptTable);
  });
  document.querySelector("#btnOptPresetSave")?.addEventListener("click", saveOptPreset);
  document.querySelector("#btnOptPresetLoad")?.addEventListener("click", loadSelectedOptPreset);
  document.querySelector("#btnOptPresetDelete")?.addEventListener("click", deleteSelectedOptPreset);
  document.querySelector("#optPresetThisSymbol")?.addEventListener("change", loadOptPresets);
  document.querySelector("#optSymbol")?.addEventListener("change", () => {
    if (document.querySelector("#optPresetThisSymbol")?.checked) loadOptPresets();
  });
  document.querySelector("#optMarket")?.addEventListener("change", () => {
    renderOptSymbolList();
    if (document.querySelector("#optPresetThisSymbol")?.checked) loadOptPresets();
  });
  document.querySelector("#optStrategy")?.addEventListener("change", syncOptStrategyUi);
  document.querySelector("#optReviewWeekly")?.addEventListener("change", saveOptReviewWeekly);
  document.querySelector("#optReviewNotifyEmail")?.addEventListener("change", saveOptReviewMail);
  document.querySelector("#optReviewNotifyTelegram")?.addEventListener("change", saveOptReviewMail);
  document.querySelector("#btnOptReviewSaveMail")?.addEventListener("click", saveOptReviewMail);
  document.querySelector("#btnOptReviewSendMail")?.addEventListener("click", sendOptReviewMail);
  document.querySelector("#optReviewEmail")?.addEventListener("change", saveOptReviewMail);
  document.querySelector("#optReviewTelegram")?.addEventListener("change", saveOptReviewMail);
  document.querySelector("#optReviewReport")?.addEventListener("click", (ev) => {
    const btn = ev.target.closest("[data-opt-review-chart]");
    if (!btn) return;
    openOptChart(btn.getAttribute("data-opt-review-chart"), {
      symbol: btn.getAttribute("data-symbol") || "",
      timeframe: btn.getAttribute("data-timeframe") || "30m",
      period: btn.getAttribute("data-period") || "13mo",
      job_id: "",
    });
  });
  document.querySelector("#btnOptReviewSaveGrid")?.addEventListener("click", saveOptReviewGrid);
  document.querySelector("#btnOptReviewToggleCfg")?.addEventListener("click", () => {
    const panel = document.querySelector("#optReviewCfg");
    toggleOptReviewCfg(!!panel?.hidden);
  });
  document.querySelector("#btnOptReviewSaveCfg")?.addEventListener("click", saveOptReviewCfg);
  document.querySelector("#btnOptReviewStart")?.addEventListener("click", startOptReview);
  document.querySelector("#btnOptReviewOpen")?.addEventListener("click", () => {
    window.open("/optimize/review", "_blank", "noopener");
  });
  document.querySelector("#btnOptReviewStop")?.addEventListener("click", stopOptReview);
  syncOptAxisUi();
  document.querySelector("#optMode")?.addEventListener("change", (ev) => {
    const full = ev.target.value === "full";
    const set = (id, val) => {
      const el = document.querySelector(id);
      if (el) el.value = val;
    };
    if (full) {
      setOptRange("optHaLen", 40, 12, 88);
      setOptRange("optHaLen2", 60, 16, 108);
      setOptRange("optOscLen", 5, 2, 11);
      setOptRange("optHaHtf", 15, 15, 30);
      setOptRange("optRr", 1.0, 0.2, 2.0);
      setOptRange("optSwing", 6, 5, 16);
      setOptRange("optMaxSame", 1, 1, 3);
      setOptRange("optTpPct", 1.5, 1.0, 2.5);
      setOptRange("optSlPct", 1.0, 0.5, 1.5);
      set("#optExitMode", "Swing RR, Percent");
      set("#optReverse", "true, false");
      set("#optRequireBar", "true, false");
      applyOptFlags({
        ha_len: true,
        ha_len2: true,
        osc_len: true,
        ha_htf: true,
        exit_mode: true,
        rr_mult: true,
        swing_bars: true,
        tp_pct: true,
        sl_pct: true,
        max_same: true,
        reverse_exit: true,
        require_bar: true,
      });
    } else {
      setOptRange("optHaLen", 48, 16, 80);
      setOptRange("optHaLen2", 72, 24, 96);
      setOptRange("optOscLen", 7, 4, 11);
      setOptRange("optHaHtf", 30, 15, 30);
      setOptRange("optRr", 1.2, 0.4, 2.0);
      setOptRange("optSwing", 8, 3, 11);
      setOptRange("optTpPct", 1.5, 0.5, 2.5);
      setOptRange("optSlPct", 0.8, 0.35, 1.5);
      setOptRange("optMaxSame", 1, 1, 2);
      set("#optExitMode", "Swing RR");
      set("#optReverse", "true");
      set("#optRequireBar", "false");
      applyOptFlags({
        ha_len: true,
        ha_len2: true,
        osc_len: true,
        ha_htf: true,
        exit_mode: false,
        rr_mult: true,
        swing_bars: true,
        tp_pct: true,
        sl_pct: true,
        max_same: true,
        reverse_exit: false,
        require_bar: false,
      });
    }
    syncOptAxisUi();
  });
}

initOptimize();
window.onOptTabShown = onOptTabShown;
if (document.querySelector("#optReviewPageRoot")) {
  const boot = typeof bootstrapAuth === "function" ? bootstrapAuth() : Promise.resolve();
  Promise.resolve(boot)
    .then(() => loadOptReview())
    .catch((err) => optReviewStatus(err.message || "Rapor alınamadı", "error"));
}
