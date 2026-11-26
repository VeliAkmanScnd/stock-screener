// Performans VIOP tab: table of VIOP signals sent to Telegram.

const VIOP_PERF_RELOAD_MS = 60_000;
let viopPerfTimer = null;

function viopPerfEsc(s) {
  return String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function viopPerfStatus(msg, kind) {
  const el = document.querySelector("#viopPerfStatus");
  if (!el) return;
  el.textContent = msg || "";
  el.classList.toggle("ok", kind === "ok");
  el.classList.toggle("error", kind === "error");
}

// Excel "General" style: 2 decimals at most, no trailing zeros (149, 99.4, 16.72).
function viopPerfPrice(v) {
  if (v == null || Number.isNaN(Number(v))) return "";
  return String(Number(Number(v).toFixed(2)));
}

function viopPerfPct(v) {
  if (v == null || Number.isNaN(Number(v))) return "";
  return `${Number(v).toFixed(2)}%`;
}

function viopPerfSuccess(v) {
  if (v == null || Number.isNaN(Number(v))) return "N/A";
  return String(Number(Number(v).toFixed(2)));
}

const VIOP_PERF_ROW_CLASS = { good: "is-good", mixed: "is-mixed", bad: "is-bad" };
const VIOP_PERF_FLAG_CLASS = { good: "is-good", bad: "is-bad" };

function viopPerfRowHtml(r) {
  const rowCls = VIOP_PERF_ROW_CLASS[r.row_class] || "";
  const oneCls = VIOP_PERF_FLAG_CLASS[r.one_pct_class] || "";
  const resCls = VIOP_PERF_FLAG_CLASS[r.result_class] || "";
  const oneTitle = r.reached_1pct ? "Sinyal yönünde %1 gitti" : "";
  const resTitle =
    r.result_class === "bad"
      ? "%1 gittikten sonra stop oldu"
      : r.result_class === "good"
        ? "Yönünde ilerledi, stop olmadı"
        : "";
  const title = r.source ? ` title="${viopPerfEsc(r.source)}"` : "";
  return `<tr class="${rowCls}"${title}>
    <td>${viopPerfEsc(r.date)}</td>
    <td>${viopPerfEsc(r.time)}</td>
    <td>${viopPerfEsc(r.contract)}</td>
    <td>${viopPerfEsc(r.direction)}</td>
    <td>${viopPerfEsc(viopPerfSuccess(r.success_pct))}</td>
    <td>${viopPerfEsc(viopPerfPrice(r.entry))}</td>
    <td>${viopPerfEsc(viopPerfPrice(r.tp))}</td>
    <td>${viopPerfEsc(viopPerfPrice(r.sl))}</td>
    <td>${viopPerfEsc(viopPerfPrice(r.current))}</td>
    <td>${viopPerfEsc(viopPerfPct(r.max_change_pct))}</td>
    <td>${viopPerfEsc(r.days)} Gün</td>
    <td class="viop-perf-flag ${oneCls}" title="${viopPerfEsc(oneTitle)}"></td>
    <td class="viop-perf-flag ${resCls}" title="${viopPerfEsc(resTitle)}"></td>
    <td class="viop-perf-del"><button type="button" data-viop-del="${r.id}" aria-label="${viopPerfEsc(`${r.contract} ${r.date} ${r.time} kaydını sil`)}" title="Sil">×</button></td>
  </tr>`;
}

function viopPerfRenderSummary(summary) {
  const set = (sel, v) => {
    const el = document.querySelector(sel);
    if (el) el.textContent = String(v ?? 0);
  };
  set("#viopPerfCntGood", summary?.good);
  set("#viopPerfCntMixed", summary?.mixed);
  set("#viopPerfCntBad", summary?.bad);
  set("#viopPerfCntOpen", summary?.open);
}

async function loadViopPerf() {
  const body = document.querySelector("#viopPerfBody");
  if (!body) return;
  try {
    const res = await apiFetch("/api/viop-perf");
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Liste yüklenemedi");
    const rows = data.rows || [];
    viopPerfRenderSummary(data.summary);
    if (!rows.length) {
      body.innerHTML = '<tr class="empty"><td colspan="14">Henüz VIOP sinyali yok.</td></tr>';
      return;
    }
    body.innerHTML = rows.map(viopPerfRowHtml).join("");
  } catch (err) {
    body.innerHTML = `<tr class="empty"><td colspan="14">${viopPerfEsc(err.message)}</td></tr>`;
  }
}

async function refreshViopPerfPrices() {
  const btn = document.querySelector("#btnViopPerfRefresh");
  if (btn) btn.disabled = true;
  viopPerfStatus("Fiyatlar kontrol ediliyor…");
  try {
    const res = await apiFetch("/api/viop-perf/refresh", { method: "POST" });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      viopPerfStatus(data.detail || "Güncellenemedi", "error");
      return;
    }
    await loadViopPerf();
    viopPerfStatus(
      `Güncellendi: ${data.checked ?? 0} sinyal kontrol edildi, ${data.closed ?? 0} kapandı.`,
      "ok"
    );
  } catch (err) {
    viopPerfStatus(err.message, "error");
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function deleteViopPerfRow(id) {
  if (!confirm("Bu sinyal tablodan silinsin mi?")) return;
  const res = await apiFetch(`/api/viop-perf/${id}`, { method: "DELETE" });
  if (res.ok) {
    await loadViopPerf();
    viopPerfStatus("Silindi.", "ok");
  } else {
    const data = await res.json().catch(() => ({}));
    viopPerfStatus(data.detail || "Silinemedi", "error");
  }
}

function stopViopPerfTimer() {
  if (viopPerfTimer) clearInterval(viopPerfTimer);
  viopPerfTimer = null;
}

function onPerfViopTabShown() {
  viopPerfStatus("");
  loadViopPerf();
  stopViopPerfTimer();
  // The server updates hourly; re-read while the tab is open so rows stay current.
  viopPerfTimer = setInterval(() => {
    if (document.querySelector("#perfViopPanel")?.classList.contains("hidden")) {
      stopViopPerfTimer();
      return;
    }
    loadViopPerf();
  }, VIOP_PERF_RELOAD_MS);
}

function initViopPerfPanel() {
  document.querySelector("#btnViopPerfReload")?.addEventListener("click", loadViopPerf);
  document.querySelector("#btnViopPerfRefresh")?.addEventListener("click", refreshViopPerfPrices);
  document.querySelector("#viopPerfBody")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-viop-del]");
    if (btn) deleteViopPerfRow(parseInt(btn.dataset.viopDel, 10));
  });
}

document.addEventListener("DOMContentLoaded", initViopPerfPanel);
