const BRIDGE_BASE = "http://127.0.0.1:8765";

const els = {
  bridgeBadge: document.getElementById("bridgeBadge"),
  offlineBox: document.getElementById("offlineBox"),
  subjectInput: document.getElementById("subjectInput"),
  btnRefreshSubject: document.getElementById("btnRefreshSubject"),
  subjectWebInfo: document.getElementById("subjectWebInfo"),
  typeSelect: document.getElementById("typeSelect"),
  limitSelect: document.getElementById("limitSelect"),
  headlessCheck: document.getElementById("headlessCheck"),
  loginState: document.getElementById("loginState"),
  keyState: document.getElementById("keyState"),
  rawStats: document.getElementById("rawStats"),
  ocrMergeStats: document.getElementById("ocrMergeStats"),
  btnRunAll: document.getElementById("btnRunAll"),
  btnRepair: document.getElementById("btnRepair"),
  btnLogin: document.getElementById("btnLogin"),
  btnScrape: document.getElementById("btnScrape"),
  btnOcr: document.getElementById("btnOcr"),
  btnMerge: document.getElementById("btnMerge"),
  btnExport: document.getElementById("btnExport"),
  btnOpenHtml: document.getElementById("btnOpenHtml"),
  btnOpenOutput: document.getElementById("btnOpenOutput"),
  btnStop: document.getElementById("btnStop"),
  exportedFiles: document.getElementById("exportedFiles"),
  jobDot: document.getElementById("jobDot"),
  jobLabel: document.getElementById("jobLabel"),
  progressText: document.getElementById("progressText"),
  progressBarWrap: document.getElementById("progressBarWrap"),
  progressBarFill: document.getElementById("progressBarFill"),
  logOutput: document.getElementById("logOutput"),
  apiKeyInput: document.getElementById("apiKeyInput"),
  modelSelect: document.getElementById("modelSelect"),
  btnSaveEnv: document.getElementById("btnSaveEnv"),
  saveEnvMsg: document.getElementById("saveEnvMsg"),
};

const actionButtons = [
  els.btnRunAll,
  els.btnRepair,
  els.btnLogin,
  els.btnScrape,
  els.btnOcr,
  els.btnMerge,
  els.btnExport,
];

let pollTimer = null;
let lastLogSignature = "";
let lastWebExamsInfo = null; // { subject, examType, title, exams: [{id, count}] }
let webCheckSeq = 0;

const EXAM_TYPE_LABELS = {
  FE: "Đề FE",
  PE: "Đề PE",
  all: "Tất cả",
};

function escapeHtml(text) {
  return String(text || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function resetLimitOptionLabels() {
  const defaults = [
    ["", "Toàn bộ đề"],
    ["1", "Thử 1 đề"],
    ["3", "3 đề"],
    ["5", "5 đề"],
  ];
  Array.from(els.limitSelect.options).forEach((opt) => {
    const found = defaults.find(([val]) => val === opt.value);
    if (found) opt.textContent = found[1];
  });
}

function renderSubjectWebSummary() {
  if (!lastWebExamsInfo || lastWebExamsInfo.subject !== getSubject() || lastWebExamsInfo.examType !== els.typeSelect.value) {
    return;
  }
  const { subject, examType, title, exams } = lastWebExamsInfo;
  const totalExams = exams.length;
  const totalQuestions = exams.reduce((sum, ex) => sum + ex.count, 0);

  const sumFirst = (n) => exams.slice(0, n).reduce((sum, ex) => sum + ex.count, 0);
  Array.from(els.limitSelect.options).forEach((opt) => {
    if (opt.value === "") {
      opt.textContent = `Toàn bộ (${totalExams} đề · ${totalQuestions} câu)`;
    } else if (opt.value === "1") {
      opt.textContent = totalExams >= 1 ? `Thử 1 đề (${sumFirst(1)} câu)` : "Thử 1 đề";
    } else {
      const n = Number(opt.value);
      const take = Math.min(n, totalExams);
      opt.textContent = totalExams > 0 ? `${n} đề (${sumFirst(take)} câu)` : `${n} đề`;
    }
  });

  const typeLabel = EXAM_TYPE_LABELS[examType] || examType;
  const limitRaw = els.limitSelect.value;
  let willScanText = `Sẽ quét: <strong>${totalExams} đề · ${totalQuestions} câu</strong>`;
  if (limitRaw) {
    const take = Math.min(Number(limitRaw), totalExams);
    willScanText = `Sẽ quét: <strong>${take} đề · ${sumFirst(take)} câu</strong>`;
  }

  const cleanTitle = title || subject;
  if (totalExams === 0) {
    els.subjectWebInfo.className = "subject-web-info is-warn";
    els.subjectWebInfo.innerHTML =
      `<div class="sw-title">📘 ${escapeHtml(cleanTitle)}</div>` +
      `<div>Không có đề thuộc mục <strong>${escapeHtml(typeLabel)}</strong>.</div>`;
    return;
  }

  els.subjectWebInfo.className = "subject-web-info is-ok";
  els.subjectWebInfo.innerHTML =
    `<div class="sw-title">📘 ${escapeHtml(cleanTitle)}</div>` +
    `<div>Trên web (${escapeHtml(typeLabel)}): <strong>${totalExams} đề · ${totalQuestions} câu</strong> → ${willScanText}</div>`;
}

function parseExamsFromDocument(doc, examType) {
  const rows = Array.from(doc.querySelectorAll("main.fuo-main .fuo-card .exam-list-row"));
  const wanted = String(examType || "all").toUpperCase();
  const parsed = [];

  for (const row of rows) {
    const viewLink = row.querySelector('a.btn[href^="/exams/"]');
    const codeLink = row.querySelector('a[href^="/exams/"]:not(.btn)');
    const href = (viewLink && viewLink.getAttribute("href")) || (codeLink && codeLink.getAttribute("href")) || "";
    const idMatch = href.match(/\/exams\/([^/?#]+)/);
    if (!idMatch) continue;

    const isFe = Boolean(row.querySelector(".badge-fe"));
    const isPe = Boolean(row.querySelector(".badge-pe"));
    const detectedType = isFe ? "FE" : isPe ? "PE" : "OTHER";
    if ((wanted === "FE" || wanted === "PE") && detectedType !== wanted) {
      continue;
    }

    const text = row.textContent || "";
    const countMatch = text.match(/(\d+)\s*(?:câu|ảnh|mục)/i);
    const count = countMatch ? Number(countMatch[1]) : 0;
    parsed.push({ id: idMatch[1], count });
  }
  return parsed;
}

async function checkSubjectOnWeb() {
  const subject = getSubject();
  const examType = els.typeSelect.value;
  if (!/^[A-Z0-9]{2,15}$/.test(subject)) {
    lastWebExamsInfo = null;
    resetLimitOptionLabels();
    els.subjectWebInfo.className = "subject-web-info is-warn";
    els.subjectWebInfo.textContent = "⚠️ Mã môn chưa hợp lệ (ví dụ: ENW493C, PRF192, DBI202).";
    return;
  }

  const seq = ++webCheckSeq;
  const tabParam = examType === "FE" ? "fe" : examType === "PE" ? "pe" : "exams";
  const startUrl = `https://futhanhlam.tech/subjects/${encodeURIComponent(subject)}?tab=${tabParam}`;

  els.btnRefreshSubject.disabled = true;
  els.btnRefreshSubject.textContent = "⏳ Đang tải...";
  els.subjectWebInfo.className = "subject-web-info is-loading";
  els.subjectWebInfo.textContent = `Đang kiểm tra số đề & số câu của ${subject} trên web...`;

  try {
    const parser = new DOMParser();
    const visited = new Set();
    const pending = [startUrl];
    const seenIds = new Set();
    const exams = [];
    let title = "";
    let pageCount = 0;

    while (pending.length > 0 && pageCount < 10) {
      const url = pending.shift();
      if (visited.has(url)) continue;
      visited.add(url);
      pageCount += 1;

      const resp = await fetch(url, { credentials: "include", cache: "no-store" });
      if (seq !== webCheckSeq) return;

      if (resp.status === 404) {
        lastWebExamsInfo = null;
        resetLimitOptionLabels();
        els.subjectWebInfo.className = "subject-web-info is-warn";
        els.subjectWebInfo.textContent = `⚠️ Không tìm thấy môn "${subject}" trên futhanhlam.tech.`;
        return;
      }
      if (!resp.ok) {
        throw new Error(`HTTP ${resp.status}`);
      }

      const html = await resp.text();
      if (seq !== webCheckSeq) return;
      const doc = parser.parseFromString(html, "text/html");

      if (!doc.querySelector("main.fuo-main .fuo-tabs-bar")) {
        lastWebExamsInfo = null;
        resetLimitOptionLabels();
        els.subjectWebInfo.className = "subject-web-info is-warn";
        els.subjectWebInfo.textContent = `⚠️ Không tìm thấy môn "${subject}" hoặc chưa đăng nhập futhanhlam.tech.`;
        return;
      }

      if (!title) {
        const h1 = doc.querySelector(".fuo-page-header h1");
        title = h1 ? (h1.textContent || "").replace(/\s+/g, " ").trim() : subject;
      }

      for (const item of parseExamsFromDocument(doc, examType)) {
        if (!seenIds.has(item.id)) {
          seenIds.add(item.id);
          exams.push(item);
        }
      }

      const nextLinks = Array.from(doc.querySelectorAll('.pagination a[href^="/subjects/"]'));
      for (const a of nextLinks) {
        const href = a.getAttribute("href") || "";
        if (!href) continue;
        const fullUrl = new URL(href, "https://futhanhlam.tech").toString();
        if (!visited.has(fullUrl) && !pending.includes(fullUrl)) {
          pending.push(fullUrl);
        }
      }
    }

    lastWebExamsInfo = { subject, examType, title, exams };
    renderSubjectWebSummary();
  } catch (err) {
    if (seq !== webCheckSeq) return;
    lastWebExamsInfo = null;
    resetLimitOptionLabels();
    els.subjectWebInfo.className = "subject-web-info is-warn";
    els.subjectWebInfo.textContent = `⚠️ Không kiểm tra được môn ${subject} trên web (${err && err.message ? err.message : "lỗi mạng"}).`;
  } finally {
    if (seq === webCheckSeq) {
      els.btnRefreshSubject.disabled = false;
      els.btnRefreshSubject.textContent = "🔄 Cập nhật";
    }
  }
}

async function refreshSubjectAll() {
  saveUiPrefs();
  await Promise.all([fetchStatus(), checkSubjectOnWeb()]);
}

function extractSubjectFromUrl(url) {
  if (!url) return "";
  const m = String(url).match(/\/subjects\/([A-Za-z0-9]{2,15})/);
  if (m) return m[1].toUpperCase();
  const m2 = String(url).match(/__([A-Z0-9]{2,15})__/);
  if (m2) return m2[1].toUpperCase();
  return "";
}

function getSubject() {
  return (els.subjectInput.value || "").trim().toUpperCase();
}

function saveUiPrefs() {
  try {
    chrome.storage.local.set({
      subject: getSubject(),
      examType: els.typeSelect.value,
      limit: els.limitSelect.value,
      headless: els.headlessCheck.checked,
    });
  } catch (_) {}
}

async function initSubjectAndPrefs() {
  const qs = new URLSearchParams(window.location.search);
  const paramSubject = (qs.get("subject") || "").trim().toUpperCase();

  let stored = {};
  try {
    stored = await chrome.storage.local.get(["subject", "examType", "limit", "headless"]);
  } catch (_) {}

  let tabSubject = "";
  if (!paramSubject) {
    try {
      const tabs = await chrome.tabs.query({ active: true, currentWindow: true });
      if (tabs && tabs[0] && tabs[0].url) {
        tabSubject = extractSubjectFromUrl(tabs[0].url);
      }
    } catch (_) {}
  }

  els.subjectInput.value = paramSubject || tabSubject || stored.subject || "ENW493C";
  if (stored.examType) els.typeSelect.value = stored.examType;
  if (stored.limit !== undefined) els.limitSelect.value = stored.limit;
  if (stored.headless !== undefined) els.headlessCheck.checked = Boolean(stored.headless);
}

function setBridgeOnline(online) {
  if (online) {
    els.bridgeBadge.textContent = "● Đã kết nối";
    els.bridgeBadge.className = "status-pill is-online";
    els.offlineBox.hidden = true;
  } else {
    els.bridgeBadge.textContent = "● Chưa kết nối";
    els.bridgeBadge.className = "status-pill is-offline";
    els.offlineBox.hidden = false;
    actionButtons.forEach((b) => (b.disabled = true));
    els.btnStop.hidden = true;
  }
}

function renderStatus(data) {
  setBridgeOnline(true);
  const env = data.env || {};
  const stats = data.stats || {};
  const job = data.job || {};
  const running = job.state === "running";

  els.loginState.textContent = env.has_login_profile ? `✓ ${env.profile_browser || "OK"}` : "Chưa có";
  els.loginState.className = env.has_login_profile ? "stat-ok" : "stat-warn";

  els.keyState.textContent = env.has_gemini_key ? "✓ Sẵn sàng" : "Thiếu key";
  els.keyState.className = env.has_gemini_key ? "stat-ok" : "stat-warn";

  if (env.gemini_model && document.activeElement !== els.modelSelect) {
    els.modelSelect.value = env.gemini_model;
  }

  els.rawStats.textContent = `${stats.raw_exams || 0} / ${stats.raw_questions || 0}`;
  els.ocrMergeStats.textContent = `${stats.ocr_ok || 0} / ${stats.merged_questions || 0}`;

  const errCount = Number(stats.error_questions || 0);
  if (errCount > 0) {
    els.btnRepair.textContent = `🔧 Khắc phục ${errCount} câu lỗi ảnh/OCR`;
    els.btnRepair.className = "btn btn-warn-alert btn-full";
  } else {
    els.btnRepair.textContent = "🔧 Quét & Sửa câu lỗi (ảnh / OCR)";
    els.btnRepair.className = "btn btn-warn-soft btn-full";
  }

  if (stats.exported_files && stats.exported_files.length > 0) {
    els.exportedFiles.hidden = false;
    els.exportedFiles.textContent = `Đã xuất: ${stats.exported_files.join(" · ")}`;
  } else {
    els.exportedFiles.hidden = true;
  }

  actionButtons.forEach((btn) => {
    btn.disabled = running;
  });
  els.btnStop.hidden = !running;

  const stateLabels = {
    idle: "Sẵn sàng",
    running: job.label || "Đang chạy...",
    done: `Xong lúc ${job.finished_at || ""}`,
    error: job.error_message || "Có lỗi xảy ra",
    stopped: "Đã dừng tác vụ",
  };
  els.jobLabel.textContent = stateLabels[job.state] || "Sẵn sàng";
  els.jobDot.className = `job-dot is-${job.state || "idle"}`;

  if (job.progress_total > 0) {
    const pct = Math.min(100, Math.round((job.progress_current / job.progress_total) * 100));
    els.progressBarWrap.hidden = false;
    els.progressBarFill.style.width = `${pct}%`;
    els.progressText.textContent = `${job.progress_current}/${job.progress_total} (${pct}%)`;
  } else {
    els.progressBarWrap.hidden = true;
    els.progressText.textContent = "";
  }

  const logs = Array.isArray(job.logs) ? job.logs : [];
  if (logs.length > 0) {
    const sig = `${logs.length}:${logs[logs.length - 1]}`;
    if (sig !== lastLogSignature) {
      lastLogSignature = sig;
      const nearBottom =
        els.logOutput.scrollHeight - els.logOutput.scrollTop - els.logOutput.clientHeight < 40;
      els.logOutput.textContent = logs.join("\n");
      if (nearBottom || running) {
        els.logOutput.scrollTop = els.logOutput.scrollHeight;
      }
    }
  }
}

async function fetchStatus() {
  const subject = getSubject();
  try {
    const resp = await fetch(
      `${BRIDGE_BASE}/api/status?subject=${encodeURIComponent(subject)}`,
      { cache: "no-store" }
    );
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    const data = await resp.json();
    renderStatus(data);
  } catch (_) {
    setBridgeOnline(false);
  }
}

async function runAction(action) {
  saveUiPrefs();
  const subject = getSubject();
  if (["scrape", "merge", "export", "repair", "run_all"].includes(action) && !/^[A-Z0-9]{2,15}$/.test(subject)) {
    els.logOutput.textContent = "[Lỗi] Hãy nhập mã môn hợp lệ (ví dụ: ENW493C).";
    els.subjectInput.focus();
    return;
  }

  const payload = {
    action,
    params: {
      subject,
      exam_type: els.typeSelect.value,
      limit: els.limitSelect.value ? Number(els.limitSelect.value) : null,
      headless: els.headlessCheck.checked,
      browser: "auto",
    },
  };

  try {
    const resp = await fetch(`${BRIDGE_BASE}/api/run`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await resp.json();
    if (!resp.ok || !data.ok) {
      const errMsg = String(data.error || "Không khởi chạy được lệnh.");
      if (action === "repair" && errMsg.includes("không được hỗ trợ")) {
        // Tương thích ngược nếu user chưa tắt/bật lại start_bridge.bat bản cũ
        els.logOutput.textContent =
          "[Lưu ý] Cửa sổ start_bridge.bat đang chạy bản cũ chưa có nút Sửa lỗi tổng hợp.\n" +
          "→ Đang tự động chạy lại OCR để bù câu lỗi... (Để dùng đủ chức năng tải lại ảnh hỏng, hãy tắt và mở lại start_bridge.bat)";
        await runAction("ocr");
        return;
      }
      els.logOutput.textContent = `[Lỗi] ${errMsg}`;
      return;
    }
    lastLogSignature = "";
    await fetchStatus();
  } catch (_) {
    setBridgeOnline(false);
  }
}

async function stopAction() {
  try {
    await fetch(`${BRIDGE_BASE}/api/stop`, { method: "POST" });
    await fetchStatus();
  } catch (_) {
    setBridgeOnline(false);
  }
}

async function openHtmlStudy() {
  const subject = getSubject();
  if (!/^[A-Z0-9]{2,15}$/.test(subject)) {
    els.logOutput.textContent = "[Lỗi] Hãy nhập mã môn hợp lệ (ví dụ: ENW493C).";
    els.subjectInput.focus();
    return;
  }
  try {
    const resp = await fetch(`${BRIDGE_BASE}/api/open-html`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ subject }),
    });
    if (resp.status === 404) {
      await runAction("export");
      return;
    }
    const data = await resp.json();
    if (!resp.ok || !data.ok) {
      els.logOutput.textContent = `[Lỗi] ${data.error || "Không mở được trang HTML ôn tập."}`;
      return;
    }
    els.logOutput.textContent = `Đã tạo & mở trang HTML ôn tập:\n${data.path}`;
    await fetchStatus();
  } catch (_) {
    setBridgeOnline(false);
  }
}

async function openOutputFolder() {
  try {
    const resp = await fetch(`${BRIDGE_BASE}/api/open-output`, { method: "POST" });
    const data = await resp.json();
    if (!data.ok) {
      els.logOutput.textContent = `[Lỗi] ${data.error || "Không mở được thư mục output."}`;
    }
  } catch (_) {
    setBridgeOnline(false);
  }
}

async function saveEnvConfig() {
  els.saveEnvMsg.style.color = "#64748b";
  els.saveEnvMsg.textContent = "Đang lưu...";
  try {
    const body = { gemini_model: els.modelSelect.value };
    const keyVal = els.apiKeyInput.value.trim();
    if (keyVal) body.gemini_api_key = keyVal;

    const resp = await fetch(`${BRIDGE_BASE}/api/save-env`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const data = await resp.json();
    if (!resp.ok || !data.ok) {
      els.saveEnvMsg.style.color = "#dc2626";
      els.saveEnvMsg.textContent = data.error || "Lưu thất bại.";
      return;
    }
    els.apiKeyInput.value = "";
    els.saveEnvMsg.style.color = "#16a34a";
    els.saveEnvMsg.textContent = "Đã lưu cấu hình vào .env!";
    await fetchStatus();
  } catch (_) {
    els.saveEnvMsg.style.color = "#dc2626";
    els.saveEnvMsg.textContent = "Chưa kết nối tới start_bridge.bat.";
  }
}

function wireEvents() {
  actionButtons.forEach((btn) => {
    btn.addEventListener("click", () => {
      const action = btn.getAttribute("data-action");
      if (action) runAction(action);
    });
  });

  els.btnStop.addEventListener("click", stopAction);
  els.btnOpenHtml.addEventListener("click", openHtmlStudy);
  els.btnOpenOutput.addEventListener("click", openOutputFolder);
  els.btnSaveEnv.addEventListener("click", saveEnvConfig);
  els.btnRefreshSubject.addEventListener("click", refreshSubjectAll);

  els.typeSelect.addEventListener("change", () => {
    refreshSubjectAll();
  });

  els.limitSelect.addEventListener("change", () => {
    saveUiPrefs();
    renderSubjectWebSummary();
    fetchStatus();
  });

  els.headlessCheck.addEventListener("change", () => {
    saveUiPrefs();
  });

  els.subjectInput.addEventListener("change", () => {
    saveUiPrefs();
    fetchStatus();
  });

  els.subjectInput.addEventListener("keydown", (ev) => {
    if (ev.key === "Enter") {
      ev.preventDefault();
      refreshSubjectAll();
    }
  });

  els.subjectInput.addEventListener("input", () => {
    els.subjectInput.value = els.subjectInput.value.toUpperCase();
    if (!lastWebExamsInfo || lastWebExamsInfo.subject !== getSubject()) {
      resetLimitOptionLabels();
    }
  });
}

(async function boot() {
  wireEvents();
  await initSubjectAndPrefs();
  await fetchStatus();
  checkSubjectOnWeb();
  pollTimer = window.setInterval(fetchStatus, 1000);
  window.addEventListener("unload", () => {
    if (pollTimer) window.clearInterval(pollTimer);
  });
})();
