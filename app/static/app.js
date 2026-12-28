/* MedData Collector — front-end */
"use strict";

// ══════════════════ helpers ══════════════════
const $ = (sel, el = document) => el.querySelector(sel);
const $$ = (sel, el = document) => [...el.querySelectorAll(sel)];

async function api(path, opts = {}) {
  const o = { headers: {}, ...opts };
  if (o.body && typeof o.body !== "string") {
    o.headers["Content-Type"] = "application/json";
    o.body = JSON.stringify(o.body);
  }
  const r = await fetch(path, o);
  let data = null;
  try { data = await r.json(); } catch (e) { /* non-json */ }
  if (!r.ok) {
    const msg = (data && (data.detail || data.error)) || `HTTP ${r.status}`;
    throw new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
  }
  return data;
}

function toast(msg, isErr = false) {
  const t = $("#toast");
  t.textContent = msg;
  t.className = "toast" + (isErr ? " err" : "");
  clearTimeout(t._h);
  t._h = setTimeout(() => t.classList.add("hidden"), 4200);
}

function esc(v) {
  if (v === null || v === undefined) return "";
  return String(v).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function fmtSize(n) {
  if (n === null || n === undefined) return "";
  if (n < 1024) return n + " B";
  if (n < 1048576) return (n / 1024).toFixed(1) + " KB";
  if (n < 1073741824) return (n / 1048576).toFixed(1) + " MB";
  return (n / 1073741824).toFixed(2) + " GB";
}

function fmtDate(v) {
  if (!v) return "";
  try {
    const d = new Date(v.endsWith("Z") || v.includes("+") ? v : v + "Z");
    return d.toLocaleString();
  } catch (e) { return String(v); }
}

function badge(v) {
  const cls = String(v || "").toLowerCase().replace(/[^a-z]/g, "");
  return `<span class="badge ${esc(cls)}">${esc(v)}</span>`;
}

function renderTable(el, cols, rows, opts = {}) {
  if (!rows || !rows.length) {
    el.innerHTML = `<div class="empty">${esc(opts.empty || "No data")}</div>`;
    return;
  }
  const head = cols.map(c => `<th>${esc(c.label || c)}</th>`).join("");
  const key = c => (typeof c === "string" ? c : c.key);
  const body = rows.map(r => {
    const tds = cols.map(c => {
      const k = key(c);
      let v = r[k];
      if (c.render) v = c.render(v, r);
      else if (v === null || v === undefined) v = "";
      else if (typeof v === "object") v = JSON.stringify(v);
      else v = String(v);
      const trunc = v.length > 60 && !c.render ? " trunc" : "";
      return `<td class="${trunc}" title="${esc(v)}">${v}</td>`;
    }).join("");
    return `<tr ${opts.rowAttrs ? opts.rowAttrs(r) : ""}>${tds}</tr>`;
  }).join("");
  el.innerHTML = `<table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table>`;
}

// ══════════════════ navigation ══════════════════
const pageLoaders = {};

function goto(page) {
  if (!document.getElementById("page-" + page)) page = "dashboard";
  $$("#nav a").forEach(a => a.classList.toggle("active", a.dataset.page === page));
  $$("main .page").forEach(s => s.classList.toggle("active", s.id === "page-" + page));
  if (location.hash !== "#" + page) location.hash = page;
  if (pageLoaders[page]) pageLoaders[page]();
}

$$("#nav a").forEach(a => a.addEventListener("click", () => goto(a.dataset.page)));
window.addEventListener("hashchange", () => {
  const p = location.hash.replace("#", "");
  if (p) goto(p);
});

// ══════════════════ dashboard ══════════════════
pageLoaders.dashboard = async () => {
  try {
    const ov = await api("/api/overview");
    const j = ov.jobs;
    $("#overview-cards").innerHTML = `
      <div class="card"><div class="lbl">Sources</div><div class="num">${ov.collectors.length}</div>
        <div class="sub">${ov.collectors.filter(c => c.ok).length} online</div></div>
      <div class="card"><div class="lbl">Scans</div><div class="num">${ov.raw.scans}</div>
        <div class="sub">${ov.raw.output_dirs} output folders</div></div>
      <div class="card"><div class="lbl">Datasets</div><div class="num">${ov.datasets}</div>
        <div class="sub">ready for processing</div></div>
      <div class="card ${j.failed ? "bad" : "good"}"><div class="lbl">Jobs</div>
        <div class="num">${j.running} <span style="font-size:14px;color:var(--muted)">active</span></div>
        <div class="sub">${j.done} ok · ${j.failed} failed</div></div>
      <div class="card"><div class="lbl">Schedules</div><div class="num">${ov.active_schedules}</div>
        <div class="sub">enabled</div></div>`;

    $("#overview-sources").innerHTML = ov.collectors.map(c => `
      <div class="card source-card" style="margin-bottom:10px">
        <div class="row"><strong>${esc(c.title)}</strong>
          <span class="badge ${c.ok ? "ok" : "err"}">${c.ok ? "ready" : "error"}</span></div>
        <div class="desc">${esc(c.description)}</div>
        <div class="desc">${c.status && c.status.scans !== undefined
          ? `${c.status.scans} scans · ${c.status.master_active ?? "-"} active records`
          : esc(c.status && c.status.error ? c.status.error : "")}</div>
      </div>`).join("") || `<div class="empty">No sources</div>`;

    renderTable($("#overview-jobs"),
      [{ key: "id", label: "#" }, { key: "type", label: "Type" }, { key: "source", label: "Source" },
       { key: "status", label: "Status",
         render: (v, r) => badge(r.paused && v === "running" ? "paused" : v) },
       { key: "progress", label: "%", render: v => esc(v) },
       { key: "created_at", label: "Created", render: fmtDate }],
      ov.recent_jobs, { empty: "No jobs yet" });

    renderTable($("#overview-datasets"),
      [{ key: "name", label: "Name" }, { key: "rows", label: "Rows" },
       { key: "columns", label: "Columns" }, { key: "status", label: "Status", render: badge },
       { key: "created_at", label: "Created", render: fmtDate }],
      ov.recent_datasets, { empty: "No datasets — go to Processing" });
  } catch (e) { toast(e.message, true); }
};

// ══════════════════ sources & scan ══════════════════
let selectedSource = "kvno";

pageLoaders.sources = async () => {
  try {
    const cols = await api("/api/collectors");
    $("#sources-list").innerHTML = cols.map(c => `
      <div class="card source-card">
        <div class="row"><strong>${esc(c.title)}</strong>
          <span class="badge ${c.ok ? "ok" : "err"}">${c.ok ? "online" : "offline"}</span></div>
        <div class="desc">${esc(c.description)}</div>
        <div class="desc mono">${esc(c.base_url)}</div>
        <div class="row">
          <button class="small" data-test="${esc(c.name)}">Test connection</button>
          <button class="small primary" data-pick="${esc(c.name)}">Select</button>
        </div>
      </div>`).join("");
    $$("[data-test]").forEach(b => b.onclick = async () => {
      b.disabled = true; b.textContent = "Checking...";
      try {
        const r = await api(`/api/collectors/${b.dataset.test}/test`, { method: "POST" });
        toast(r.ok ? `OK — ${r.detail}` : `Failed — ${r.detail}`, !r.ok);
      } catch (e) { toast(e.message, true); }
      b.disabled = false; b.textContent = "Test connection";
    });
    $$("[data-pick]").forEach(b => b.onclick = () => pickSource(b.dataset.pick));
    pickSource(selectedSource, false);
  } catch (e) { toast(e.message, true); }
};

function pickSource(name, scroll = true) {
  selectedSource = name;
  $("#scan-source-label").textContent = `— ${name}`;
  const f = $("#scan-form");
  f.dataset.source = name;
  // prefill from settings
  api("/api/settings").then(s => {
    const g = k => s[k];
    if (g("kvno.address")) f.address.value = g("kvno.address");
    if (g("kvno.page_size")) f.page_size.value = g("kvno.page_size");
    if (g("kvno.near_km")) f.near_km.value = g("kvno.near_km");
    if (g("kvno.sleep_seconds")) f.sleep_seconds.value = g("kvno.sleep_seconds");
    if (g("kvno.max_records")) f.max_records.value = g("kvno.max_records");
    f.mode.value = g("kvno.mode") || "auto";
  }).catch(() => {});
  if (scroll) $("#scan-form-panel").scrollIntoView({ behavior: "smooth", block: "center" });
}

$("#scan-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const f = ev.target;
  const params = {
    source: f.dataset.source || selectedSource,
    mode: f.mode.value,
    max_records: f.max_records.value ? parseInt(f.max_records.value) : null,
    allow_bulk: f.allow_bulk.checked,
    address: f.address.value,
    page_size: parseInt(f.page_size.value),
    near_km: parseInt(f.near_km.value),
    sleep_seconds: parseFloat(f.sleep_seconds.value),
    second_pass: f.second_pass.checked,
  };
  if (f.base_url.value.trim()) params.base_url = f.base_url.value.trim();
  try {
    const r = await api(`/api/collectors/${params.source}/scan`, { method: "POST", body: params });
    toast(`Job #${r.job_id} started`);
    watchJob(r.job_id, "scan");
  } catch (e) { toast(e.message, true); }
});

// ══════════════════ job watcher (SSE) ══════════════════
let liveJob = null;
let liveEs = null;
let livePaused = false;

function watchJob(jobId, kind = "scan") {
  if (liveEs) { try { liveEs.close(); } catch (e) { /* ignore */ } liveEs = null; }
  liveJob = jobId;
  livePaused = false;
  const box = $("#job-live");
  box.classList.remove("hidden");
  $("#job-live-empty").classList.add("hidden");
  $("#job-live-title").textContent = `Job #${jobId} (${kind})`;
  const events = $("#job-live-events");
  events.innerHTML = "";
  $("#job-live-bar").style.width = "0%";
  const cancelBtn = $("#job-cancel");
  const pauseBtn = $("#job-pause");
  cancelBtn.disabled = false;
  pauseBtn.disabled = false;
  pauseBtn.textContent = "⏸ Pause";
  pauseBtn.classList.remove("paused");

  const log = (txt, isErr) => {
    const line = document.createElement("div");
    if (isErr) line.className = "err";
    line.textContent = txt;
    events.appendChild(line);
    events.scrollTop = events.scrollHeight;
  };

  cancelBtn.onclick = async () => {
    cancelBtn.disabled = true;
    pauseBtn.disabled = true;
    try {
      await api(`/api/jobs/${jobId}/cancel`, { method: "POST" });
      log("■ Cancel requested — the job stops at the next checkpoint");
      toast("Cancel requested");
    } catch (e) {
      toast(e.message, true);
      cancelBtn.disabled = false;
      pauseBtn.disabled = livePaused;
    }
  };

  pauseBtn.onclick = async () => {
    pauseBtn.disabled = true;
    try {
      await api(`/api/jobs/${jobId}/${livePaused ? "resume" : "pause"}`, { method: "POST" });
      // state confirmed by the next paused/resumed event
    } catch (e) {
      toast(e.message, true);
      pauseBtn.disabled = false;
    }
  };

  const es = new EventSource(`/api/jobs/${jobId}/events`);
  liveEs = es;
  es.onmessage = (m) => {
    let ev;
    try { ev = JSON.parse(m.data); } catch (e) { return; }
    let txt = "";
    switch (ev.kind) {
      case "message": txt = ev.message; break;
      case "scan": txt = `Scan: ${ev.scan_id}`; break;
      case "page": txt = `Page ${ev.page} ok — ${ev.records} records (total ${ev.total})`; break;
      case "record": txt = `Record ok — new: ${ev.new_records}`; break;
      case "stage": txt = `Step: ${ev.step} (${ev.rows} rows)`; break;
      case "loaded": txt = `Loaded: ${ev.rows} rows, ${ev.columns} columns`; break;
      case "report": txt = `Report: scope=${ev.report.scope}, unique=${ev.report.unique_records}`; break;
      case "stopped": txt = `Stopped: ${ev.reason}`; break;
      case "error": txt = `Error (${ev.unit || "?"}) page=${ev.page ?? "-"} idx=${ev.idx ?? "-"}: ${ev.error || ""}`; break;
      case "paused":
        livePaused = true;
        pauseBtn.disabled = false;
        pauseBtn.textContent = "▶ Resume";
        pauseBtn.classList.add("paused");
        $("#job-live-msg").textContent = "Paused";
        txt = "⏸ Paused — the job has stopped";
        break;
      case "resumed":
        livePaused = false;
        pauseBtn.disabled = false;
        pauseBtn.textContent = "⏸ Pause";
        pauseBtn.classList.remove("paused");
        $("#job-live-msg").textContent = "Resuming...";
        txt = "▶ Resuming the job";
        break;
      case "cancel_requested":
        txt = "■ Cancel requested...";
        break;
      case "job_end":
        txt = ev.status === "failed" ? `Failed: ${ev.error || ""}` :
              ev.status === "cancelled" ? "The job was cancelled" : "Completed";
        break;
      case "hello": case "bye": return;
      default: txt = JSON.stringify(ev);
    }
    const line = document.createElement("div");
    if (ev.kind === "error" || (ev.kind === "job_end" && ev.status === "failed")) line.className = "err";
    line.textContent = txt;
    events.appendChild(line);
    events.scrollTop = events.scrollHeight;
    if (ev.message) $("#job-live-msg").textContent = ev.message;
    if (typeof ev.progress === "number") {
      $("#job-live-bar").style.width = Math.round(ev.progress * 100) + "%";
    }
    if (ev.kind === "page" && ev.total) {
      const pages = Math.max(1, Math.ceil(ev.total / (ev.page_size || 10)));
      $("#job-live-bar").style.width = Math.min(100, Math.round((ev.page / pages) * 100)) + "%";
    }
    if (ev.kind === "job_end") {
      es.close();
      liveEs = null;
      liveJob = null;
      pauseBtn.disabled = true;
      cancelBtn.disabled = true;
      const expBtn = $("#scan-export");
      const expStatus = $("#scan-export-status");
      if (kind === "export") {
        if (expBtn) expBtn.disabled = false;
        if (ev.status === "done") {
          api(`/api/jobs/${jobId}`).then(j => {
            const out = (j.result && j.result.output) || "";
            const folder = out ? out.split(/[\\/]/).pop() : "";
            const msg = folder ? `Export completed — files in output/${folder}/ (Files page)` : "Export completed";
            if (expStatus) expStatus.textContent = folder
              ? `✓ Exported to output/${folder}/ — open the Files page` : "✓ Exported";
            toast(msg);
          }).catch(() => { if (expStatus) expStatus.textContent = "✓ Exported"; toast("Export completed"); });
          if (pageLoaders.scans) pageLoaders.scans();
        } else {
          if (expStatus) expStatus.textContent = "";
          if (ev.status === "cancelled") toast("Export cancelled");
          else toast(ev.error || "Export failed", true);
        }
      } else if (ev.status === "done") toast("Job completed");
      else if (ev.status === "cancelled") toast("Job cancelled");
      else toast(ev.error || "Job failed", true);
      if (kind === "scan" && pageLoaders.scans) pageLoaders.scans();
      if (location.hash === "#dashboard" && pageLoaders.dashboard) pageLoaders.dashboard();
    }
  };
  es.onerror = () => { /* the server guarantees job_end; EventSource reconnects on its own */ };
}

// ══════════════════ scans / results ══════════════════
let currentScan = null;

pageLoaders.scans = async () => {
  try {
    const cols = await api("/api/collectors");
    const sel = $("#scans-source");
    const prev = sel.value;
    sel.innerHTML = cols.map(c => `<option value="${esc(c.name)}">${esc(c.title)}</option>`).join("");
    if (prev && cols.some(c => c.name === prev)) sel.value = prev;
    await loadScans();
  } catch (e) { toast(e.message, true); }
};

$("#scans-refresh").onclick = () => loadScans();
$("#scans-source").onchange = () => loadScans();

async function loadScans() {
  const src = $("#scans-source").value;
  try {
    const scans = await api(`/api/scans/${src}`);
    renderTable($("#scans-table"),
      [{ key: "scan_id", label: "Scan", render: v => `<a data-scan="${esc(v)}">${esc(v)}</a>` },
       { key: "state", label: "State", render: badge },
       { key: "scope", label: "Scope", render: v => v ? badge(v) : "" },
       { key: "total_last", label: "Total" },
       { key: "unique_records", label: "Unique" },
       { key: "created_at", label: "Created", render: fmtDate },
       { key: "_act", label: "Actions", render: (_, r) =>
          `<button class="small" data-open="${esc(r.scan_id)}">View</button>` }],
      scans, { empty: "No scans yet — go to Sources" });
    $$("[data-open]").forEach(b => b.onclick = () => openScan(b.dataset.open));
    $$("[data-scan]").forEach(a => a.onclick = () => openScan(a.dataset.scan));
  } catch (e) { toast(e.message, true); }
}

async function openScan(scanId) {
  const src = $("#scans-source").value;
  currentScan = { source: src, id: scanId };
  const expStatus = $("#scan-export-status");
  if (expStatus) expStatus.textContent = "";
  const expBtn = $("#scan-export");
  if (expBtn) expBtn.disabled = false;
  $("#scan-detail").classList.remove("hidden");
  $("#scan-detail-title").textContent = `Scan ${scanId}`;
  $("#scan-preview").innerHTML = `<div class="empty">Loading...</div>`;

  try {
    const rep = await api(`/api/scans/${src}/${scanId}/report`);
    currentScan.baseBadges = [
      badge(rep.scope),
      rep.stop_reason ? `<span class="badge warn">stopped: ${esc(rep.stop_reason)}</span>` : badge("complete"),
      `unique: ${rep.unique_records}/${rep.expected_records ?? "?"}`,
      `pages: ${rep.pages_ok}/${rep.pages_target}`,
    ].map(b => b.startsWith("<") ? b : `<span class="badge">${b}</span>`).join(" ");
    $("#scan-report-badges").innerHTML = currentScan.baseBadges;
    $("#scan-report").innerHTML = rep.reasons_not_full && rep.reasons_not_full.length
      ? `<div class="reasons">⚠ ${rep.reasons_not_full.map(esc).join("<br>⚠ ")}</div>`
      : `<div class="muted">✔ Full scan</div>`;
    await loadScanTable();
    $("#scan-detail").scrollIntoView({ behavior: "smooth", block: "nearest" });
  } catch (e) {
    currentScan.baseBadges = badge("no report");
    $("#scan-report-badges").innerHTML = currentScan.baseBadges;
    $("#scan-report").innerHTML = `<div class="muted">${esc(e.message)} — press «Export» to create it.</div>`;
    $("#scan-preview").innerHTML = "";
  }
}

$("#scan-table-sel").onchange = () => loadScanTable();

async function loadScanTable() {
  if (!currentScan) return;
  const { source, id } = currentScan;
  const table = $("#scan-table-sel").value;
  try {
    const pv = await api(`/api/scans/${source}/${id}/preview?table=${table}&limit=100`);
    const cols = pv.columns.map(c => ({ key: c, label: c }));
    renderTable($("#scan-preview"), cols, pv.rows, { empty: "Empty" });
    $("#scan-report-badges").innerHTML =
      (currentScan.baseBadges || "") + ` <span class="badge">${pv.total} rows (${table})</span>`;
  } catch (e) {
    $("#scan-preview").innerHTML = `<div class="empty">${esc(e.message)}</div>`;
  }
}

$("#scan-export").onclick = async () => {
  if (!currentScan) return;
  const btn = $("#scan-export");
  const status = $("#scan-export-status");
  btn.disabled = true;
  if (status) status.textContent = "Exporting…";
  try {
    const r = await api(`/api/scans/${currentScan.source}/${currentScan.id}/export`, { method: "POST" });
    toast(`Export job #${r.job_id} started — progress at the top of the page`);
    watchJob(r.job_id, "export");
  } catch (e) {
    btn.disabled = false;
    if (status) status.textContent = "";
    toast(e.message, true);
  }
};

$("#scan-to-processing").onclick = async () => {
  if (!currentScan) return;
  try {
    const r = await api(`/api/scans/${currentScan.source}/${currentScan.id}/raw-export`, { method: "POST" });
    toast(`Job #${r.job_id} — master will be added as a dataset`);
    watchJob(r.job_id, "export");
  } catch (e) { toast(e.message, true); }
};

// ══════════════════ processing ══════════════════
pageLoaders.processing = async () => { await refreshDatasets(); await refreshRuns(); };

async function refreshDatasets() {
  try {
    const rows = await api("/api/datasets");
    renderTable($("#datasets-table"),
      [{ key: "id", label: "# " }, { key: "name", label: "Name" },
       { key: "file_format", label: "Type" },
       { key: "rows", label: "Rows" }, { key: "columns", label: "Columns" },
       { key: "status", label: "Status", render: badge },
       { key: "created_at", label: "Created", render: fmtDate },
       { key: "_a", label: "", render: (_, r) =>
          `<button class="small danger" data-del="${r.id}">Delete</button>` }],
      rows, { empty: "No datasets — upload a file above" });
    $$("[data-del]").forEach(b => b.onclick = async () => {
      if (!confirm("Delete dataset?")) return;
      try { await api(`/api/datasets/${b.dataset.del}`, { method: "DELETE" }); refreshDatasets(); toast("Deleted"); }
      catch (e) { toast(e.message, true); }
    });
    const sel = $("#process-dataset-sel");
    const prev = sel.value;
    sel.innerHTML = rows.map(d => `<option value="${d.id}">${esc(d.name)} (${d.rows}×${d.columns})</option>`).join("");
    if (prev) sel.value = prev;
  } catch (e) { toast(e.message, true); }
}

$("#dataset-upload").onclick = async () => {
  const inp = $("#dataset-file");
  if (!inp.files.length) { toast("Choose a file first", true); return; }
  const fd = new FormData();
  fd.append("file", inp.files[0]);
  $("#upload-status").textContent = "Uploading...";
  try {
    const r = await fetch("/api/datasets/upload", { method: "POST", body: fd });
    const d = await r.json();
    if (!r.ok) throw new Error(d.detail || "Upload failed");
    $("#upload-status").textContent = `OK: ${d.name} (${d.rows}×${d.columns})`;
    inp.value = "";
    toast("Uploaded");
    refreshDatasets();
  } catch (e) { $("#upload-status").textContent = ""; toast(e.message, true); }
};

$("#process-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const f = ev.target;
  const formats = $$("input[name=fmt]:checked", f).map(i => i.value);
  if (!formats.length) { toast("Select at least one format", true); return; }
  if (!f.dataset_id.value) { toast("No dataset selected", true); return; }
  const renameRaw = f.rename_columns.value.trim();
  let rename = {};
  if (renameRaw) {
    try { rename = JSON.parse(renameRaw); } catch (e) { toast("The rename JSON is not valid", true); return; }
  }
  const params = {
    dataset_id: parseInt(f.dataset_id.value),
    options: {
      output_formats: formats,
      drop_duplicates: f.drop_duplicates.checked,
      strip_strings: f.strip_strings.checked,
      to_snake_case: f.to_snake_case.checked,
      drop_columns: f.drop_columns.value,
      rename_columns: rename,
      numeric_columns: f.numeric_columns.value,
      date_columns: f.date_columns.value,
      fill_na: f.fill_na.value,
      sheet_name: f.sheet_name.value,
    },
  };
  try {
    const r = await api("/api/process", { method: "POST", body: params });
    toast(`Processing job #${r.job_id} started`);
    $("#process-live").classList.remove("hidden");
    $("#process-bar").style.width = "5%";
    watchProcessJob(r.job_id);
  } catch (e) { toast(e.message, true); }
});

function watchProcessJob(jobId) {
  const es = new EventSource(`/api/jobs/${jobId}/events`);
  es.onmessage = (m) => {
    let ev; try { ev = JSON.parse(m.data); } catch (e) { return; }
    if (ev.message) $("#process-msg").textContent = ev.message;
    if (typeof ev.progress === "number") $("#process-bar").style.width = Math.round(ev.progress) + "%";
    if (ev.kind === "stage") $("#process-bar").style.width =
      Math.min(95, parseInt($("#process-bar").style.width || 0) + 15) + "%";
    if (ev.kind === "job_end") {
      es.close();
      if (ev.status === "done") {
        $("#process-bar").style.width = "100%";
        toast("Processing completed");
        refreshRuns(); refreshDatasets();
      } else if (ev.status === "failed") {
        toast(ev.error || "Processing failed", true);
      } else if (ev.status === "cancelled") {
        toast("Processing cancelled");
      }
    }
  };
}

async function refreshRuns() {
  try {
    const runs = await api("/api/process/runs");
    renderTable($("#process-runs"),
      [{ key: "id", label: "#" }, { key: "dataset_id", label: "Dataset" },
       { key: "status", label: "Status", render: badge },
       { key: "stats", label: "Output rows",
         render: s => s && s.rows_out !== undefined ? s.rows_out : "" },
       { key: "created_at", label: "Date", render: fmtDate },
       { key: "_a", label: "", render: (_, r) =>
          `<button class="small" data-run="${r.id}">View</button>` }],
      runs, { empty: "No processing runs yet" });
    $$("[data-run]").forEach(b => b.onclick = () => showRun(parseInt(b.dataset.run)));
    if (runs.length && runs[0].status === "done") showRun(runs[0].id, false);
  } catch (e) { toast(e.message, true); }
}

async function showRun(runId, scroll = true) {
  try {
    const runs = await api("/api/process/runs");
    const run = runs.find(r => r.id === runId);
    if (!run) return;
    $("#process-detail").classList.remove("hidden");
    const st = run.stats || {};
    $("#process-stats").innerHTML = [
      `input rows: ${st.rows_in ?? "-"}`, `output rows: ${st.rows_out ?? "-"}`,
      `columns: ${st.columns_out ?? "-"}`, `duplicates: ${st.duplicates_removed ?? 0}`,
    ].map(b => `<span class="badge">${b}</span>`).join(" ") + " " +
      (st.stages || []).map(s => badge(s.step)).join(" ");

    // preview from first csv in output dir
    let previewed = false;
    if (run.output_dir) {
      try {
        const fl = await api(`/api/files?dir=${encodeURIComponent(run.output_dir)}`);
        const csv = fl.entries.find(e => e.name.endsWith(".csv"));
        if (csv) {
          const pv = await api(`/api/process/preview?path=${encodeURIComponent(csv.path)}`);
          renderTable($("#process-preview"),
            pv.columns.map(c => ({ key: c, label: c })), pv.rows, { empty: "Empty" });
          previewed = true;
        }
        $("#process-files").innerHTML = "<h4>Output files</h4>" + fl.entries.filter(e => !e.is_dir).map(e =>
          `<div><a href="/api/download?path=${encodeURIComponent(e.path)}">⬇ ${esc(e.name)}</a>
           <span class="size">(${fmtSize(e.size)})</span></div>`).join("");
      } catch (e) { /* ignore */ }
    }
    if (!previewed) $("#process-preview").innerHTML = "";
    if (scroll) $("#process-detail").scrollIntoView({ behavior: "smooth", block: "nearest" });
  } catch (e) { toast(e.message, true); }
}

// preview endpoint on demand (path-based)
async function fetchPreview(path) {
  return api(`/api/process/preview?path=${encodeURIComponent(path)}`);
}

// ══════════════════ files ══════════════════
let filesDir = "";

pageLoaders.files = () => loadFiles(filesDir);

$("#files-up").onclick = () => {
  if (!filesDir) return;
  const p = filesDir.replace(/\/+$/, "").split("/");
  p.pop();
  loadFiles(p.join("/"));
};

async function loadFiles(dir) {
  try {
    const r = await api(`/api/files?dir=${encodeURIComponent(dir || "")}`);
    filesDir = r.dir;
    $("#files-path").textContent = r.dir;
    const entries = r.entries;
    $("#files-count").textContent = `${entries.length} items`;
    renderTable($("#files-table"),
      [{ key: "name", label: "Name", render: (v, row) => row.is_dir
          ? `<a data-dir="${esc(row.path)}">📁 ${esc(v)}</a>`
          : `<a href="/api/download?path=${encodeURIComponent(row.path)}">📄 ${esc(v)}</a>` },
       { key: "size", label: "Size", render: (v, row) => row.is_dir ? "—" : fmtSize(v) },
       { key: "modified", label: "Modified", render: fmtDate },
       { key: "_a", label: "", render: (v, row) => row.is_dir ? "" :
          `<button class="small" data-proc="${esc(row.path)}">⚙ Process</button>` }],
      entries, { empty: "The folder is empty" });
    $$("[data-dir]").forEach(a => a.onclick = () => loadFiles(a.dataset.dir));
    $$("[data-proc]").forEach(b => b.onclick = async () => {
      try {
        const r2 = await api("/api/process/file", { method: "POST", body: { path: b.dataset.proc } });
        toast(`Processing job #${r2.job_id} started`);
        goto("processing");
        $("#process-live").classList.remove("hidden");
        watchProcessJob(r2.job_id);
      } catch (e) { toast(e.message, true); }
    });
  } catch (e) { toast(e.message, true); }
}

// ══════════════════ schedules ══════════════════
pageLoaders.schedules = async () => {
  try {
    const cols = await api("/api/collectors");
    $("#sched-source").innerHTML = cols.map(c => `<option value="${esc(c.name)}">${esc(c.title)}</option>`).join("");
  } catch (e) { /* ignore */ }
  await refreshSchedules();
};

async function refreshSchedules() {
  try {
    const rows = await api("/api/schedules");
    renderTable($("#schedules-table"),
      [{ key: "name", label: "Name" }, { key: "source", label: "Source" },
       { key: "mode", label: "Mode" },
       { key: "interval_hours", label: "Every (hours)" },
       { key: "enabled", label: "Enabled", render: v => badge(v ? "ok" : "off") },
       { key: "last_run", label: "Last run", render: fmtDate },
       { key: "next_run", label: "Next run", render: fmtDate },
       { key: "_a", label: "", render: (_, r) => `
          <button class="small primary" data-runnow="${r.id}">▶ Run now</button>
          <button class="small" data-toggle="${r.id}" data-v="${r.enabled ? 0 : 1}">${r.enabled ? "Disable" : "Enable"}</button>
          <button class="small danger" data-del="${r.id}">×</button>` }],
      rows, { empty: "No schedules" });
    $$("[data-runnow]").forEach(b => b.onclick = async () => {
      try { const r = await api(`/api/schedules/${b.dataset.runnow}/run`, { method: "POST" });
            toast(`Job #${r.job_id}`); watchJob(r.job_id, "scan"); }
      catch (e) { toast(e.message, true); }
    });
    $$("[data-toggle]").forEach(b => b.onclick = async () => {
      try { await api(`/api/schedules/${b.dataset.toggle}`, { method: "PUT",
            body: { enabled: b.dataset.v === "1" } }); refreshSchedules(); }
      catch (e) { toast(e.message, true); }
    });
    $$("[data-del]").forEach(b => b.onclick = async () => {
      if (!confirm("Delete schedule?")) return;
      try { await api(`/api/schedules/${b.dataset.del}`, { method: "DELETE" }); refreshSchedules(); }
      catch (e) { toast(e.message, true); }
    });
  } catch (e) { toast(e.message, true); }
}

$("#schedule-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const f = ev.target;
  try {
    await api("/api/schedules", { method: "POST", body: {
      name: f.name.value, source: f.source.value, mode: f.mode.value,
      interval_hours: parseFloat(f.interval_hours.value), enabled: f.enabled.checked,
    }});
    toast("Schedule added");
    f.reset(); f.enabled.checked = true;
    refreshSchedules();
  } catch (e) { toast(e.message, true); }
});

// ══════════════════ settings ══════════════════
pageLoaders.settings = async () => {
  try {
    const s = await api("/api/settings");
    const form = $("#settings-form");
    if (!form.dataset.built) {
      form.dataset.built = "1";
      const rows = Object.keys(s).filter(k => k.startsWith("kvno.")).map(k => {
        const v = s[k];
        const label = k.replace("kvno.", "").replace(/_/g, " ");
        let input;
        if (typeof v === "boolean")
          input = `<label class="check" style="flex-direction:row"><input type="checkbox" name="${k}" ${v ? "checked" : ""}> ${esc(label)}</label>`;
        else if (typeof v === "number")
          input = `<input type="number" step="any" name="${k}" value="${v}">`;
        else
          input = `<input type="text" name="${k}" value="${esc(v)}">`;
        return typeof v === "boolean" ? input : `<label>${esc(label)}${input}</label>`;
      }).join("");
      form.innerHTML = rows;
    }
  } catch (e) { toast(e.message, true); }
};

$("#settings-save").onclick = async () => {
  const form = $("#settings-form");
  const payload = {};
  $$("input[name]", form).forEach(i => {
    const k = i.name;
    if (i.type === "checkbox") payload[k] = i.checked;
    else if (i.type === "number") payload[k] = parseFloat(i.value);
    else payload[k] = i.value;
  });
  try {
    await api("/api/settings", { method: "POST", body: payload });
    $("#settings-status").textContent = "Saved ✔ " + new Date().toLocaleTimeString();
    toast("Settings saved");
  } catch (e) { toast(e.message, true); }
};

// ══════════════════ audit ══════════════════
pageLoaders.audit = async () => {
  try {
    const rows = await api("/api/audit");
    renderTable($("#audit-table"),
      [{ key: "id", label: "#" }, { key: "action", label: "Action" },
       { key: "detail", label: "Detail" },
       { key: "created_at", label: "Time", render: fmtDate }],
      rows, { empty: "No entries" });
  } catch (e) { toast(e.message, true); }
};

// ══════════════════ boot ══════════════════
(async function boot() {
  const p = location.hash.replace("#", "") || "dashboard";
  goto(p);
  setInterval(() => {
    const active = $(".page.active");
    if (active && active.id === "page-dashboard" && !liveJob) pageLoaders.dashboard();
  }, 15000);
})();
