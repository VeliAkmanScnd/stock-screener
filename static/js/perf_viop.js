// Performans VIOP tab: table of VIOP signals sent to Telegram.

const VIOP_PERF_RELOAD_MS = 60_000;
let viopPerfTimer = null;
let viopPerfLoadSeq = 0;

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

const VIOP_PERF_ROW_CLASS = { good: "is-good", mixed: "is-mixed", bad: "is-bad", notice: "is-notice" };
const VIOP_PERF_FLAG_CLASS = { good: "is-good", bad: "is-bad" };

function viopPerfRowHtml(r) {
  const rowCls = VIOP_PERF_ROW_CLASS[r.row_class] || "";
  const oneCls = VIOP_PERF_FLAG_CLASS[r.one_pct_class] || "";
  const resCls = VIOP_PERF_FLAG_CLASS[r.result_class] || "";
  const oneTitle = r.reached_1pct ? "Sinyal yönünde %1 gitti" : "";
  const resTitle =
    r.status === "tp"
      ? "Telegram’daki TP fiyatına geldi"
      : r.status === "sl"
        ? "Stop oldu"
        : r.status === "reverse"
          ? "Ters sinyal gelince kapatıldı"
          : r.status === "notification"
            ? "Açık pozisyon varken geldi, pozisyon açılmadı"
            : "";
  const resText =
    r.status === "tp"
      ? "TP"
      : r.status === "sl"
        ? "Stop"
        : r.status === "reverse"
          ? "Reverse"
          : r.status === "notification"
            ? "Bildirim"
            : "";
  const title = r.source ? ` title="${viopPerfEsc(r.source)}"` : "";
  return `<tr class="${rowCls}"${title}>
    <td>${viopPerfEsc(r.date)}</td>
    <td>${viopPerfEsc(r.time)}</td>
    <td>${viopPerfEsc(r.contract)}</td>
    <td>${viopPerfEsc(r.direction)}</td>
    <td>${viopPerfEsc(r.level_label || "—")}</td>
    <td>${viopPerfEsc(viopPerfSuccess(r.success_pct))}</td>
    <td>${viopPerfEsc(viopPerfPrice(r.entry))}</td>
    <td>${viopPerfEsc(viopPerfPrice(r.tp))}</td>
    <td>${viopPerfEsc(viopPerfPrice(r.sl))}</td>
    <td>${viopPerfEsc(viopPerfPrice(r.current))}</td>
    <td>${viopPerfEsc(viopPerfPct(r.max_change_pct))}</td>
    <td>${r.status === "sl" ? viopPerfEsc(viopPerfPct(r.stop_pct)) : ""}</td>
    <td>${r.days == null ? "" : `${viopPerfEsc(r.days)} Gün`}</td>
    <td class="viop-perf-flag ${oneCls}" title="${viopPerfEsc(oneTitle)}">${r.reached_1pct ? "Evet" : ""}</td>
    <td class="viop-perf-flag ${resCls}" title="${viopPerfEsc(resTitle)}">${resText}</td>
    <td class="viop-perf-del">${
      typeof currentUser !== "undefined" && currentUser?.role === "admin"
        ? `<button type="button" data-viop-del="${r.id}" aria-label="${viopPerfEsc(`${r.contract} ${r.date} ${r.time} kaydını sil`)}" title="Sil">×</button>`
        : ""
    }</td>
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
  set("#viopPerfCntNotice", summary?.notices);
}

async function loadViopPerf() {
  const body = document.querySelector("#viopPerfBody");
  if (!body) return;
  const seq = ++viopPerfLoadSeq;
  try {
    const query = viopPerfQuery();
    const res = await apiFetch(`/api/viop-perf${query ? `?${query}` : ""}`);
    const data = await res.json();
    // A newer request (filter typed meanwhile) owns the table.
    if (seq !== viopPerfLoadSeq) return;
    if (!res.ok) throw new Error(data.detail || "Liste yüklenemedi");
    const rows = data.rows || [];
    viopPerfRenderSummary(data.summary);
    viopPerfRenderCount(rows.length, data.total_all ?? rows.length, data.summary);
    if (!rows.length) {
      const msg = data.total_all
        ? "Filtreye uyan sinyal yok."
        : "Henüz VIOP sinyali yok.";
      body.innerHTML = `<tr class="empty"><td colspan="16">${msg}</td></tr>`;
      return;
    }
    body.innerHTML = rows.map(viopPerfRowHtml).join("");
  } catch (err) {
    if (seq !== viopPerfLoadSeq) return;
    body.innerHTML = `<tr class="empty"><td colspan="16">${viopPerfEsc(err.message)}</td></tr>`;
  }
}

const VIOP_PERF_FILTER_FIELDS = [
  ["date_from", "#viopPerfDateFrom"],
  ["date_to", "#viopPerfDateTo"],
  ["contract", "#viopPerfContract"],
  ["direction", "#viopPerfDirection"],
  ["level", "#viopPerfLevel"],
  ["min_success", "#viopPerfMinSuccess"],
  ["one_pct", "#viopPerfOnePct"],
  ["outcome", "#viopPerfOutcome"],
];

function viopPerfQuery() {
  const params = new URLSearchParams();
  for (const [name, selector] of VIOP_PERF_FILTER_FIELDS) {
    const value = (document.querySelector(selector)?.value || "").trim();
    if (value) params.set(name, value);
  }
  return params.toString();
}

function viopPerfRate(summary) {
  const decided = Number(summary?.decided || 0);
  if (!decided || summary?.success_rate == null) return "başarı —";
  const rate = Number(summary.success_rate).toLocaleString("tr-TR", {
    minimumFractionDigits: Number.isInteger(summary.success_rate) ? 0 : 1,
    maximumFractionDigits: 1,
  });
  return `başarı %${rate} (${summary.wins}/${decided})`;
}

function viopPerfRenderCount(shown, total, summary) {
  const el = document.querySelector("#viopPerfCount");
  if (!el) return;
  const signals = summary?.signals ?? shown;
  const notices = Number(summary?.notices || 0);
  const count = shown === total ? `${signals} sinyal` : `${shown} / ${total} satır`;
  const noticeBit = notices ? ` · ${notices} bildirim` : "";
  el.textContent = `${count}${noticeBit} · ${viopPerfRate(summary)}`;
  el.title =
    "Başarı, ekrandaki kapanmış işlemlerden Telegram TP fiyatına gelenlerin oranıdır. Açık işlemler ve bildirimler orana girmez.";
}

function clearViopPerfFilters() {
  for (const [, selector] of VIOP_PERF_FILTER_FIELDS) {
    const el = document.querySelector(selector);
    if (el) el.value = "";
  }
  loadViopPerf();
}

async function exportViopPerfExcel() {
  const btn = document.querySelector("#btnViopPerfExport");
  if (btn) btn.disabled = true;
  viopPerfStatus("Excel hazırlanıyor…");
  try {
    const query = viopPerfQuery();
    const res = await apiFetch(`/api/viop-perf/export.xlsx${query ? `?${query}` : ""}`);
    if (!res.ok) {
      const data = await res.json().catch(() => ({}));
      viopPerfStatus(data.detail || "İndirme başarısız", "error");
      return;
    }
    const blob = await res.blob();
    const disposition = res.headers.get("Content-Disposition") || "";
    const match = /filename="([^"]+)"/i.exec(disposition);
    const filename =
      match?.[1] || `performans-viop-${new Date().toISOString().slice(0, 10)}.xlsx`;
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    a.rel = "noopener";
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
    viopPerfStatus("Excel indirildi.", "ok");
  } catch (err) {
    viopPerfStatus(err.message || "İndirme başarısız", "error");
  } finally {
    if (btn) btn.disabled = false;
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

async function backfillMissedViopTelegram() {
  const btn = document.querySelector("#btnViopPerfBackfill");
  if (btn) btn.disabled = true;
  viopPerfStatus("TG’ye gitmeyen sinyaller ekleniyor…");
  try {
    const res = await apiFetch("/api/viop-perf/backfill-missed?days=60", { method: "POST" });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      viopPerfStatus(data.detail || "Backfill başarısız", "error");
      return;
    }
    await loadViopPerf();
    viopPerfStatus(
      `Eklendi: ${data.added ?? 0} sinyal (${data.runs_missed ?? 0} tarama, ${data.reclassified ?? 0} bildirim).`,
      "ok"
    );
  } catch (err) {
    viopPerfStatus(err.message || "Backfill başarısız", "error");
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
  let debounce = null;
  const reloadSoon = () => {
    clearTimeout(debounce);
    debounce = setTimeout(loadViopPerf, 250);
  };
  for (const [, selector] of VIOP_PERF_FILTER_FIELDS) {
    const el = document.querySelector(selector);
    if (!el) continue;
    // Typing waits a moment; pickers and selects apply at once.
    el.addEventListener(el.matches("input[type=search], input[type=number]") ? "input" : "change", reloadSoon);
  }
  document.querySelector("#btnViopPerfClear")?.addEventListener("click", clearViopPerfFilters);
  document.querySelector("#btnViopPerfExport")?.addEventListener("click", exportViopPerfExcel);
  document.querySelector("#btnViopPerfBackfill")?.addEventListener("click", backfillMissedViopTelegram);
  document.querySelector("#btnViopPerfReload")?.addEventListener("click", loadViopPerf);
  document.querySelector("#btnViopPerfRefresh")?.addEventListener("click", refreshViopPerfPrices);
  document.querySelector("#viopPerfBody")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-viop-del]");
    if (btn) deleteViopPerfRow(parseInt(btn.dataset.viopDel, 10));
  });
}

document.addEventListener("DOMContentLoaded", initViopPerfPanel);
