(() => {
  if (window.__FU_QUIZ_TOOL_MOUNTED__) return;
  window.__FU_QUIZ_TOOL_MOUNTED__ = true;

  function detectSubject() {
    const path = window.location.pathname || "";
    const m = path.match(/\/subjects\/([A-Za-z0-9]{2,15})/);
    if (m) return m[1].toUpperCase();
    const m2 = path.match(/__([A-Z0-9]{2,15})__/);
    if (m2) return m2[1].toUpperCase();
    const bc = document.querySelector(".breadcrumb a[href^='/subjects/']");
    if (bc) {
      const href = bc.getAttribute("href") || "";
      const m3 = href.match(/\/subjects\/([A-Za-z0-9]{2,15})/);
      if (m3) return m3[1].toUpperCase();
    }
    return "";
  }

  const host = document.createElement("div");
  host.id = "fu-quiz-tool-host";
  host.style.position = "fixed";
  host.style.left = "16px";
  host.style.bottom = "16px";
  host.style.zIndex = "2147482000";
  document.documentElement.appendChild(host);

  const shadow = host.attachShadow({ mode: "open" });

  const style = document.createElement("style");
  style.textContent = `
    .wrap {
      display: flex;
      flex-direction: column;
      align-items: flex-start;
      gap: 8px;
      font-family: "Segoe UI", system-ui, sans-serif;
    }
    .panel {
      width: 394px;
      height: 580px;
      max-height: calc(100vh - 96px);
      border: 1px solid #cbd5e1;
      border-radius: 14px;
      overflow: hidden;
      background: #f1f5f9;
      box-shadow: 0 20px 50px rgba(15, 23, 42, 0.28);
      display: none;
    }
    .panel.open {
      display: block;
    }
    .panel iframe {
      width: 100%;
      height: 100%;
      border: none;
      display: block;
    }
    .fab {
      border: none;
      border-radius: 999px;
      padding: 8px 15px 8px 10px;
      background: linear-gradient(135deg, #2563eb, #0284c7);
      color: #fff;
      font-size: 13px;
      font-weight: 700;
      cursor: pointer;
      box-shadow: 0 8px 24px rgba(37, 99, 235, 0.35);
      display: inline-flex;
      align-items: center;
      gap: 7px;
    }
    .fab-logo {
      width: 20px;
      height: 20px;
      border-radius: 5px;
      display: block;
      flex-shrink: 0;
    }
    .fab:hover {
      filter: brightness(1.06);
    }
  `;

  const wrap = document.createElement("div");
  wrap.className = "wrap";

  const panel = document.createElement("div");
  panel.className = "panel";

  const iframe = document.createElement("iframe");
  iframe.title = "FU Quiz Tool Panel";

  const logoUrl = chrome.runtime.getURL("icons/icon48.png");

  const fab = document.createElement("button");
  fab.type = "button";
  fab.className = "fab";

  function renderFabContent(open) {
    fab.replaceChildren();
    if (open) {
      const label = document.createElement("span");
      label.textContent = "✕ Đóng Quiz Tool";
      fab.appendChild(label);
    } else {
      const img = document.createElement("img");
      img.className = "fab-logo";
      img.src = logoUrl;
      img.alt = "";
      const label = document.createElement("span");
      label.textContent = "Quiz Tool";
      fab.appendChild(img);
      fab.appendChild(label);
    }
  }

  renderFabContent(false);

  let isOpen = false;
  fab.addEventListener("click", () => {
    isOpen = !isOpen;
    if (isOpen) {
      const subject = detectSubject();
      const base = chrome.runtime.getURL("popup.html");
      iframe.src = subject ? `${base}?subject=${encodeURIComponent(subject)}` : base;
      panel.classList.add("open");
      renderFabContent(true);
    } else {
      panel.classList.remove("open");
      renderFabContent(false);
    }
  });

  panel.appendChild(iframe);
  wrap.appendChild(panel);
  wrap.appendChild(fab);
  shadow.appendChild(style);
  shadow.appendChild(wrap);
})();
