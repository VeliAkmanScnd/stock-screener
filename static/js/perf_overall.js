// Overall Performans: enabled alarms + live VIOP TP/Stop pies.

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

function renderOverallReport(data) {
  const o = data.overall || {};
  const hero = document.querySelector("#overallPerfHero");
  if (hero) {
    hero.innerHTML = `
      <div class="overall-stat">
        <span class="overall-stat-label">Güncel başarı</span>
        <strong class="overall-stat-value">${overallEsc(overallPct(o.current_success_pct))}</strong>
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
        <span class="overall-stat-label">TP</span>
        <strong class="is-tp">${o.tp ?? 0}</strong>
      </div>
      <div class="overall-stat">
        <span class="overall-stat-label">Stop</span>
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
    pies.innerHTML =
      overallPieCard("Sonuç dağılımı (TP / Stop / Açık / Reverse)", data.pies?.outcome || [], "") +
      overallPieCard("Kapanan işlemler (TP vs Stop)", data.pies?.closed || [], liveCenter);
  }

  const body = document.querySelector("#overallPerfBody");
  if (!body) return;
  const rows = data.alarms || [];
  if (!rows.length) {
    body.innerHTML = `<tr class="empty"><td colspan="12">Açık alarm yok — kapalı alarmlar rapora girmez.</td></tr>`;
    return;
  }
  body.innerHTML = rows
    .map((r) => {
      const pays = (r.pays || []).join(", ") || "—";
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
        <td><strong>${overallEsc(overallPct(r.current_success_pct))}</strong></td>
        <td>${overallMiniPie(r.tp || 0, r.sl || 0, r.open || 0)}</td>
      </tr>`;
    })
    .join("");
}

async function loadOverallPerf() {
  overallStatus("Yükleniyor…");
  try {
    const res = await apiFetch("/api/viop-perf/overall");
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || "Rapor yüklenemedi");
    renderOverallReport(data);
    overallStatus(
      `${data.alarm_count ?? 0} açık alarm · TP ${data.overall?.tp ?? 0} · Stop ${data.overall?.sl ?? 0}`,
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
}

document.addEventListener("DOMContentLoaded", initOverallPerfPanel);
