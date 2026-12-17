// Overall Performans: enabled alarms + live VIOP TP/Stop pies.

let overallPerfRows = [];

const OVERALL_FILTER_FIELDS = [
  ["alarm", "#overallFiltAlarm"],
  ["pay", "#overallFiltPay"],
  ["tradeMin", "#overallFiltTradeMin"],
  ["baseMin", "#overallFiltBaseMin"],
  ["tpMin", "#overallFiltTpMin"],
  ["slMin", "#overallFiltSlMin"],
  ["openMin", "#overallFiltOpenMin"],
  ["closedMin", "#overallFiltClosedMin"],
  ["remainMin", "#overallFiltRemainMin"],
  ["liveMin", "#overallFiltLiveMin"],
  ["curMin", "#overallFiltCurMin"],
];

function overallEsc(s) {
  return String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function overallStatus(msg, kind) {
  const el = document.querySelector("#overallPerfStatus");
  if (!el) return;
  el.textContent = msg || "";
  el.classList.toggle("ok", kind === "ok");
  el.classList.toggle("error", kind === "error");
}

function overallPct(v) {
  if (v == null || Number.isNaN(Number(v))) return "—";
  return `${Number(v).toFixed(2)}%`;
}

function overallNum(sel) {
  const el = document.querySelector(sel);
  if (!el) return null;
  const t = String(el.value || "").trim();
  if (!t) return null;
  const n = Number(t);
  return Number.isFinite(n) ? n : null;
}

function overallText(sel) {
  return String(document.querySelector(sel)?.value || "")
    .trim()
    .toLowerCase();
}

function overallPieStyle(slices) {
  const parts = (slices || []).filter((s) => Number(s.value) > 0);
  const total = parts.reduce((a, s) => a + Number(s.value), 0);
  if (!total) {
    return "conic-gradient(#cfd8dc 0 100%)";
  }
  let acc = 0;
  const stops = [];
  for (const s of parts) {
    const start = (acc / total) * 100;
    acc += Number(s.value);
    const end = (acc / total) * 100;
    stops.push(`${s.color} ${start}% ${end}%`);
  }
  return `conic-gradient(${stops.join(", ")})`;
}

function overallPieCard(title, slices, centerText) {
  const parts = slices || [];
  const total = parts.reduce((a, s) => a + Number(s.value || 0), 0);
  const legend = parts
    .map(
      (s) =>
        `<li><span class="overall-swatch" style="background:${overallEsc(s.color)}"></span>` +
        `${overallEsc(s.label)} <b>${Number(s.value) || 0}</b>` +
        (total ? ` · ${((100 * Number(s.value)) / total).toFixed(1)}%` : "") +
        `</li>`,
    )
    .join("");
  return `<article class="overall-pie-card">
    <h3>${overallEsc(title)}</h3>
    <div class="overall-pie-row">
      <div class="overall-pie" style="background:${overallPieStyle(parts)}" role="img"
        aria-label="${overallEsc(title)}: ${parts.map((s) => `${s.label} ${s.value}`).join(", ")}"></div>
      <div class="overall-pie-center">${overallEsc(centerText || "")}</div>
    </div>
    <ul class="overall-pie-legend">${legend || "<li>Veri yok</li>"}</ul>
  </article>`;
}

function overallMiniPie(tp, sl, openN) {
  const slices = [
    { value: tp, color: "#2e7d32" },
    { value: sl, color: "#c62828" },
    { value: openN, color: "#546e7a" },
  ];
  return `<span class="overall-mini-pie" style="background:${overallPieStyle(slices)}"
    title="TP ${tp} · Stop ${sl} · Açık ${openN}" aria-hidden="true"></span>`;
}

function filterOverallRows(rows) {
  const alarmQ = overallText("#overallFiltAlarm");
  const payQ = overallText("#overallFiltPay");
  const tradeMin = overallNum("#overallFiltTradeMin");
  const baseMin = overallNum("#overallFiltBaseMin");
  const tpMin = overallNum("#overallFiltTpMin");
  const slMin = overallNum("#overallFiltSlMin");
  const openMin = overallNum("#overallFiltOpenMin");
  const closedMin = overallNum("#overallFiltClosedMin");
  const remainMin = overallNum("#overallFiltRemainMin");
  const liveMin = overallNum("#overallFiltLiveMin");
  const curMin = overallNum("#overallFiltCurMin");

  return (rows || []).filter((r) => {
    if (alarmQ && !String(r.alarm_name || "").toLowerCase().includes(alarmQ)) return false;
    const pays = (r.pays || []).join(" ").toLowerCase();
    if (payQ && !pays.includes(payQ)) return false;
    if (tradeMin != null && (r.trade_count == null || Number(r.trade_count) < tradeMin)) return false;
    if (baseMin != null && (r.baseline_success_pct == null || Number(r.baseline_success_pct) < baseMin))
      return false;
    if (tpMin != null && Number(r.tp || 0) < tpMin) return false;
    if (slMin != null && Number(r.sl || 0) < slMin) return false;
    if (openMin != null && Number(r.open || 0) < openMin) return false;
    if (closedMin != null && Number(r.closed || 0) < closedMin) return false;
    if (remainMin != null && (r.remaining_trades == null || Number(r.remaining_trades) < remainMin))
      return false;
    if (liveMin != null && (r.live_success_pct == null || Number(r.live_success_pct) < liveMin))
      return false;
    if (curMin != null && (r.current_success_pct == null || Number(r.current_success_pct) < curMin))
      return false;
    return true;
  });
}

function renderOverallTable(rows) {
  const body = document.querySelector("#overallPerfBody");
  if (!body) return;
  if (!rows.length) {
    body.innerHTML = `<tr class="empty"><td colspan="12">Filtreye uyan açık alarm yok.</td></tr>`;
    return;
  }
  body.innerHTML = rows
    .map((r) => {
      const pays = (r.pays || []).join(", ") || "—";
      const curTitle =
        r.combined_trades != null
          ? `Kayıtlı+canlı: ${r.combined_trades} işlem · ${r.combined_tp ?? 0} TP · ${r.combined_sl ?? 0} Stop`
          : "";
      return `<tr>
        <td>${overallEsc(r.alarm_name)}</td>
        <td>${overallEsc(pays)}</td>
        <td>${r.trade_count == null ? "—" : r.trade_count}</td>
        <td>${overallEsc(overallPct(r.baseline_success_pct))}</td>
        <td class="is-tp">${r.tp ?? 0}</td>
        <td class="is-sl">${r.sl ?? 0}</td>
        <td>${r.open ?? 0}</td>
        <td>${r.closed ?? 0}</td>
        <td>${r.remaining_trades == null ? "—" : r.remaining_trades}</td>
        <td>${overallEsc(overallPct(r.live_success_pct))}</td>
        <td title="${overallEsc(curTitle)}"><strong>${overallEsc(overallPct(r.current_success_pct))}</strong></td>
        <td>${overallMiniPie(r.tp || 0, r.sl || 0, r.open || 0)}</td>
      </tr>`;
    })
    .join("");
}

function renderOverallReport(data) {
  overallPerfRows = data.alarms || [];
  const o = data.overall || {};
  const hero = document.querySelector("#overallPerfHero");
  if (hero) {
    hero.innerHTML = `
      <div class="overall-stat">
        <span class="overall-stat-label">Güncel başarı</span>
        <strong class="overall-stat-value">${overallEsc(overallPct(o.current_success_pct))}</strong>
        <span class="hint">Kayıtlı örnek + kapanan canlı</span>
      </div>
      <div class="overall-stat">
        <span class="overall-stat-label">Canlı (TP/Stop)</span>
        <strong>${overallEsc(overallPct(o.live_success_pct))}</strong>
      </div>
      <div class="overall-stat">
        <span class="overall-stat-label">Kayıtlı (alarm ort.)</span>
        <strong>${overallEsc(overallPct(o.baseline_success_pct))}</strong>
      </div>
      <div class="overall-stat">
        <span class="overall-stat-label">Birleşik işlem</span>
        <strong>${o.combined_trades ?? 0}</strong>
        <span class="hint">${o.combined_tp ?? 0} TP · ${o.combined_sl ?? 0} Stop</span>
      </div>
      <div class="overall-stat">
        <span class="overall-stat-label">Canlı TP</span>
        <strong class="is-tp">${o.tp ?? 0}</strong>
      </div>
      <div class="overall-stat">
        <span class="overall-stat-label">Canlı Stop</span>
        <strong class="is-sl">${o.sl ?? 0}</strong>
      </div>
      <div class="overall-stat">
        <span class="overall-stat-label">Açık alarm</span>
        <strong>${data.alarm_count ?? 0}</strong>
      </div>`;
  }

  const pies = document.querySelector("#overallPerfPies");
  if (pies) {
    const liveCenter =
      o.live_success_pct != null ? overallPct(o.live_success_pct) : "—";
    const curCenter =
      o.current_success_pct != null ? overallPct(o.current_success_pct) : "—";
    pies.innerHTML =
      overallPieCard("Canlı sonuç (TP / Stop / Açık / Reverse)", data.pies?.outcome || [], "") +
      overallPieCard("Canlı kapanan (TP vs Stop)", data.pies?.closed || [], liveCenter) +
      overallPieCard("Güncel (kayıtlı + canlı kapanan)", data.pies?.current || [], curCenter);
  }

  renderOverallTable(filterOverallRows(overallPerfRows));
}

async function loadOverallPerf() {
  overallStatus("Yükleniyor…");
  try {
    const res = await apiFetch("/api/viop-perf/overall");
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || "Rapor yüklenemedi");
    renderOverallReport(data);
    const shown = filterOverallRows(overallPerfRows).length;
    overallStatus(
      `${data.alarm_count ?? 0} açık alarm · gösterilen ${shown} · TP ${data.overall?.tp ?? 0} · Stop ${data.overall?.sl ?? 0}`,
      "ok",
    );
  } catch (err) {
    overallStatus(err.message || "Rapor yüklenemedi", "error");
  }
}

function onOverallPerfTabShown() {
  const link = document.querySelector("#overallPerfPermalink");
  if (link) link.textContent = `${location.origin}/#overall-performans`;
  loadOverallPerf();
}

function initOverallPerfPanel() {
  document.querySelector("#btnOverallPerfReload")?.addEventListener("click", loadOverallPerf);
  document.querySelector("#linkViopOverall")?.addEventListener("click", (e) => {
    e.preventDefault();
    if (typeof switchAppTab === "function") switchAppTab("perf-overall");
  });
  document.querySelector('#perfOverallPanel a[href="#perf-viop"]')?.addEventListener("click", (e) => {
    e.preventDefault();
    if (typeof switchAppTab === "function") switchAppTab("perf-viop");
  });

  let debounce = null;
  const applyFilters = () => {
    clearTimeout(debounce);
    debounce = setTimeout(() => {
      const filtered = filterOverallRows(overallPerfRows);
      renderOverallTable(filtered);
      overallStatus(
        `${overallPerfRows.length} açık alarm · gösterilen ${filtered.length}`,
        "ok",
      );
    }, 200);
  };
  for (const [, sel] of OVERALL_FILTER_FIELDS) {
    const el = document.querySelector(sel);
    if (!el) continue;
    el.addEventListener(el.matches("input[type=search]") ? "input" : "change", applyFilters);
    if (el.matches("input[type=number]")) el.addEventListener("input", applyFilters);
  }
}

document.addEventListener("DOMContentLoaded", initOverallPerfPanel);
