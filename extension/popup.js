const BRIDGE_BASE = "http://127.0.0.1:8765";

const els = {
  bridgeBadge: document.getElementById("bridgeBadge"),
  offlineBox: document.getElementById("offlineBox"),
  subjectInput: document.getElementById("subjectInput"),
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

  [els.subjectInput, els.typeSelect, els.limitSelect, els.headlessCheck].forEach((el) => {
    el.addEventListener("change", () => {
      saveUiPrefs();
      fetchStatus();
    });
  });

  els.subjectInput.addEventListener("input", () => {
    els.subjectInput.value = els.subjectInput.value.toUpperCase();
  });
}

(async function boot() {
  wireEvents();
  await initSubjectAndPrefs();
  await fetchStatus();
  pollTimer = window.setInterval(fetchStatus, 1000);
  window.addEventListener("unload", () => {
    if (pollTimer) window.clearInterval(pollTimer);
  });
})();
