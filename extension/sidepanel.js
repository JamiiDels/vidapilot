// Side Panel UI script for AI PC Bridge (strict MV3 CSP compliant)

// Creator links for VidaPilot Support / Donate and Custom Tool inquiries
const DEFAULT_CREATOR_LINKS = {
  supportUrl: "https://francisdeliso8.gumroad.com/l/support-vidapilot",
  workEmail: "francisdeliso28@gmail.com"
};

const CUSTOM_TOOL_SUBJECT = "VidaPilot — Custom AI / Automation Tool Request";
const CUSTOM_TOOL_BRIEF = `Hi Francis! I'd like to request a custom automation tool.

1. Apps or websites to automate:
2. Steps you currently do manually:
3. Goal / timeline:`;

const UNIVERSAL_AI_PROMPT = `You are connected to the user's PC through "VidaPilot".
Emit ONE JSON command inside <ai_pc_action>...</ai_pc_action> tags per step.

Available Browser DOM actions (fast & exact):
- {"action":"browser_action","sub_action":"scan_elements"}
- {"action":"browser_action","sub_action":"click_by_id","element_id":1}
- {"action":"browser_action","sub_action":"type_by_id","element_id":2,"text":"hello"}
- {"action":"browser_action","sub_action":"scroll_page","direction":"down"}
- {"action":"browser_action","sub_action":"list_tabs"}

Available Desktop PC actions (0-1000 normalized grid, 500,500 = screen center):
- {"action":"capture_screen"}  (returns screenshot with red LAST CLICK crosshair)
- {"action":"mouse_click","norm_x":500,"norm_y":500,"button":"left"}
- {"action":"mouse_move","norm_x":500,"norm_y":500}
- {"action":"mouse_scroll","clicks":-3}
- {"action":"keyboard_type","text":"hello world"}
- {"action":"keyboard_hotkey","hotkey":"ctrl+c"}

Safety Rules:
- Always call capture_screen after a desktop click to inspect the red crosshair and self-correct if needed.
- Never attempt to read passwords or bypass user confirmation prompts.
- When finished, do not emit a tag; summarize the result.`;

const GUMROAD_PRO_URL = "https://francisdeliso8.gumroad.com/l/vidapilot-pro";
const GUMROAD_TEAM_URL = "https://francisdeliso8.gumroad.com/l/vidapilot-team";
const GUMROAD_PRO_PRODUCT_ID = "cqfQNL4ZdPC7aaq80D6azw==";
const GUMROAD_TEAM_PRODUCT_ID = "W9mUkAeqr16Nhp7-400l0A==";

let currentState = { connected: false, armed: false, safety_mode: "confirm_risky" };
let extLicenseState = { active: false, tier: "free", label: "Free • 1 AI", masked_key: "" };
let creatorLinks = { ...DEFAULT_CREATOR_LINKS };
let activeApproval = null;
let lastScannedElements = null;
let logCount = 0;
let manualSetupExpanded = false;
let isMiniMode = false;

const el = (id) => document.getElementById(id);

function applyMiniMode(mini, persist = false) {
  isMiniMode = Boolean(mini);
  const shell = document.querySelector(".app-shell");
  shell.classList.toggle("mini-mode", isMiniMode);
  el("miniQuickStrip").classList.toggle("hidden", !isMiniMode);
  el("modeToggleBtn").textContent = isMiniMode ? "Full" : "Mini";
  if (persist) {
    sendMsg({ type: "save_config", patch: { miniMode: isMiniMode } });
  }
}

function setActiveTab(tabName) {
  document.querySelectorAll(".seg-btn").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.tab === tabName);
  });
  document.querySelectorAll(".tab-pane").forEach((pane) => {
    pane.classList.toggle("active", pane.id === `tab-${tabName}`);
  });
}

function showStatusNote(text) {
  const note = el("downloadStatus");
  note.textContent = text;
  note.classList.remove("hidden");
}

function renderState(state) {
  currentState = { ...currentState, ...(state || {}) };
  const heroCard = el("heroCard");
  const armDot = el("armDot");
  const armBadge = el("armBadge");
  const armToggleBtn = el("armToggleBtn");
  const estopBtn = el("estopBtn");
  const connBadge = el("connBadge");
  const connText = el("connText");
  const connectedBar = el("connectedBar");
  const setupCard = el("desktopSetupCard");

  if (currentState.armed) {
    heroCard.className = "hero-card armed";
    armDot.className = "pulse-dot armed";
    armBadge.textContent = "AI Control Active";
    armToggleBtn.textContent = "Pause Control";
    armToggleBtn.className = "btn btn-ghost";
    estopBtn.className = "btn btn-danger-solid";
  } else {
    heroCard.className = "hero-card safe";
    armDot.className = "pulse-dot safe";
    armBadge.textContent = "Protected • Standby";
    armToggleBtn.textContent = "Start Control";
    armToggleBtn.className = "btn btn-primary";
    estopBtn.className = "btn btn-stop-soft";
  }

  if (currentState.connected) {
    connBadge.className = "status-chip online";
    connText.textContent = "Connected";
    connectedBar.classList.remove("hidden");
    setupCard.classList.toggle("hidden", !manualSetupExpanded);
  } else {
    connBadge.className = "status-chip offline";
    connText.textContent = "Offline";
    connectedBar.classList.add("hidden");
    setupCard.classList.remove("hidden");
  }

  if (currentState.safety_mode) {
    el("safetyModeSel").value = currentState.safety_mode;
  }

  if (currentState.license) {
    renderLicenseUI(currentState.license);
  }

  const desktopPending = Array.isArray(currentState.pending_approvals)
    ? currentState.pending_approvals
    : [];
  if (desktopPending.length > 0 && (!activeApproval || activeApproval.kind === "desktop")) {
    showApproval("desktop", desktopPending[0]);
  } else if (activeApproval && activeApproval.kind === "desktop" && desktopPending.length === 0) {
    hideApproval();
  }
}

function showApproval(kind, data) {
  activeApproval = { kind, data };
  el("approvalCard").classList.remove("hidden");
  if (kind === "browser") {
    el("approvalDetails").textContent = `BROWSER ACTION\nReason: ${data.reason}\nElement: ${data.element_summary}\nURL: ${data.tab_url || ""}`;
  } else {
    el("approvalDetails").textContent = `DESKTOP PC ACTION\nReason: ${data.reason}\nWindow: ${data.window_title || "(unknown)"}\nDetails: ${JSON.stringify(data.details || {})}`;
  }
}

function hideApproval() {
  activeApproval = null;
  el("approvalCard").classList.add("hidden");
}

function appendLog(entry) {
  if (!entry) return;
  const logBox = el("auditLog");
  const div = document.createElement("div");
  const dec = String(entry.decision || "").toLowerCase();
  div.className = `log-item log-${dec}`;
  const ts = String(entry.timestamp || "").slice(-8);
  div.textContent = `${ts} [${String(entry.source || "").toUpperCase().slice(0, 3)}] ${dec.toUpperCase()} ${entry.action} ${entry.target || ""}`;
  logBox.appendChild(div);
  while (logBox.children.length > 100) {
    logBox.removeChild(logBox.firstChild);
  }
  logBox.scrollTop = logBox.scrollHeight;
  logCount += 1;
  el("logCountBadge").textContent = `${Math.min(logCount, 100)} events`;
}

function showResult(obj) {
  const box = el("cmdResult");
  box.classList.remove("hidden");
  const clone = { ...obj };
  if (clone.image_b64) clone.image_b64 = `[base64 jpeg: ${clone.image_b64.length} chars]`;
  if (clone.image_data_url) clone.image_data_url = "[shown in Home tab]";
  box.textContent = JSON.stringify(clone, null, 2);

  if (obj && obj.image_data_url) {
    el("previewWrap").classList.remove("hidden");
    el("previewImg").src = obj.image_data_url;
    const lp = obj.last_action_point;
    el("previewMeta").textContent = lp
      ? `Last Click: (${lp.norm_x}, ${lp.norm_y}) • ${obj.screen_size?.join("×")}`
      : `${obj.screen_size?.join("×")} • No clicks yet`;
  }
}

async function sendMsg(payload) {
  return await chrome.runtime.sendMessage(payload);
}

// Quick Help ("Tell Your AI") Drawer
el("helpToggleBtn").addEventListener("click", () => {
  el("helpCard").classList.toggle("hidden");
});
el("closeHelpBtn").addEventListener("click", () => {
  el("helpCard").classList.add("hidden");
});
el("helpCopyPromptBtn").addEventListener("click", async () => {
  await navigator.clipboard.writeText(UNIVERSAL_AI_PROMPT);
  const btn = el("helpCopyPromptBtn");
  btn.textContent = "Copied to Clipboard ✓";
  setTimeout(() => { btn.textContent = "Copy Prompt for Any AI Chat"; }, 1800);
});

// Mini / Full mode toggle
el("modeToggleBtn").addEventListener("click", () => applyMiniMode(!isMiniMode, true));
el("miniExpandBtn").addEventListener("click", () => applyMiniMode(false, true));
el("miniScanBtn").addEventListener("click", async () => {
  const res = await sendMsg({
    type: "run_action",
    actionObj: { action: "browser_action", sub_action: "scan_elements", show_badges: true }
  });
  if (res && res.ok) {
    lastScannedElements = res;
    el("scanCountBadge").textContent = `${res.count} items`;
  }
});
el("miniCaptureBtn").addEventListener("click", async () => {
  const res = await sendMsg({ type: "run_action", actionObj: { action: "capture_screen" } });
  if (res && res.ok) {
    applyMiniMode(false, true);
    showResult(res);
  }
});

// Tabs
document.querySelectorAll(".seg-btn").forEach((btn) => {
  btn.addEventListener("click", () => setActiveTab(btn.dataset.tab));
});

// Preset chips
document.querySelectorAll(".chip").forEach((btn) => {
  btn.addEventListener("click", () => {
    el("cmdTextarea").value = btn.dataset.preset || "";
  });
});

// Toggle setup drawer when connected
el("toggleSetupBtn").addEventListener("click", () => {
  manualSetupExpanded = !manualSetupExpanded;
  el("desktopSetupCard").classList.toggle("hidden", !manualSetupExpanded);
});

// Hero controls
el("armToggleBtn").addEventListener("click", async () => {
  const res = await sendMsg({ type: "desktop_arm", armed: !currentState.armed });
  if (res && res.state) renderState(res.state);
  else {
    showStatusNote(res?.error || "Desktop app offline. Download or open it below.");
    setActiveTab("home");
  }
});

el("estopBtn").addEventListener("click", async () => {
  hideApproval();
  const res = await sendMsg({ type: "desktop_emergency_stop", reason: "Side Panel Stop Button" });
  showResult(res || { ok: false });
});

// Approvals
el("approveBtn").addEventListener("click", async () => {
  if (!activeApproval) return;
  const { kind, data } = activeApproval;
  hideApproval();
  const res =
    kind === "browser"
      ? await sendMsg({ type: "browser_approval", approve: true })
      : await sendMsg({ type: "desktop_approval", approval_id: data.approval_id, approve: true });
  showResult(res);
});

el("denyBtn").addEventListener("click", async () => {
  if (!activeApproval) return;
  const { kind, data } = activeApproval;
  hideApproval();
  const res =
    kind === "browser"
      ? await sendMsg({ type: "browser_approval", approve: false, disarm: true })
      : await sendMsg({ type: "desktop_approval", approval_id: data.approval_id, approve: false, disarm: true });
  showResult(res);
});

// Download & Pair
el("downloadAppBtn").addEventListener("click", async () => {
  const customUrl = el("downloadUrlInput").value.trim();
  const res = await sendMsg({ type: "download_desktop_app", customUrl });
  if (res && res.ok) {
    showStatusNote(`Downloading ${res.filename}. Extract, run start_desktop_app.bat, and paste the token below.`);
  } else {
    showStatusNote(res?.error || "Download failed.");
  }
});

el("openAppBtn").addEventListener("click", () => {
  window.open("vidapilot://launch", "_self");
  showStatusNote("Opening VidaPilot via vidapilot://...");
});

el("saveTokenBtn").addEventListener("click", async () => {
  const token = el("tokenInput").value.trim();
  const res = await sendMsg({ type: "save_config", patch: { token }, reconnect: true });
  if (res && res.ok) {
    showStatusNote(token ? "Token saved. Connecting..." : "Token cleared.");
  } else {
    showStatusNote(res?.error || "Could not save token.");
  }
});

// Screen Vision & Page Elements
el("captureBtn").addEventListener("click", async () => {
  const res = await sendMsg({ type: "run_action", actionObj: { action: "capture_screen" } });
  showResult(res);
  if (res && !res.ok) {
    showStatusNote(res.reason || res.error || "Enable Control first to capture.");
  }
});

el("scanBtn").addEventListener("click", async () => {
  const res = await sendMsg({
    type: "run_action",
    actionObj: { action: "browser_action", sub_action: "scan_elements", show_badges: true }
  });
  if (res && res.ok) {
    lastScannedElements = res;
    el("scanCountBadge").textContent = `${res.count} items`;
    el("copyElementsBtn").classList.remove("hidden");
  }
  showResult(res);
});

el("copyElementsBtn").addEventListener("click", async () => {
  if (!lastScannedElements) return;
  await navigator.clipboard.writeText(JSON.stringify(lastScannedElements, null, 2));
  const btn = el("copyElementsBtn");
  const prev = btn.textContent;
  btn.textContent = "Copied Elements JSON ✓";
  setTimeout(() => { btn.textContent = prev; }, 1600);
});

el("clearBadgesBtn").addEventListener("click", async () => {
  const res = await sendMsg({
    type: "run_action",
    actionObj: { action: "browser_action", sub_action: "clear_badges" }
  });
  el("scanCountBadge").textContent = "0 items";
  el("copyElementsBtn").classList.add("hidden");
  showResult(res);
});

// AI Connect
el("copyPromptBtn").addEventListener("click", async () => {
  await navigator.clipboard.writeText(UNIVERSAL_AI_PROMPT);
  const btn = el("copyPromptBtn");
  btn.textContent = "Copied to Clipboard ✓";
  setTimeout(() => { btn.textContent = "Copy AI System Prompt"; }, 1800);
});

el("webChatChk").addEventListener("change", async (e) => {
  await sendMsg({ type: "save_config", patch: { webChatAutoDetect: Boolean(e.target.checked) } });
  appendLog({
    timestamp: new Date().toISOString().slice(11, 19),
    source: "ui",
    action: "chat_auto_run",
    target: e.target.checked ? "ON" : "OFF",
    decision: "ok"
  });
});

el("runCmdBtn").addEventListener("click", async () => {
  const raw = el("cmdTextarea").value.trim();
  if (!raw) return;
  let parsed;
  try {
    parsed = JSON.parse(raw);
  } catch (err) {
    showResult({ ok: false, error: `Invalid JSON: ${err.message}` });
    return;
  }
  const res = await sendMsg({ type: "run_action", actionObj: parsed, source: "panel" });
  showResult(res);
});

// Safety Mode auto-sync on dropdown change
el("safetyModeSel").addEventListener("change", async (e) => {
  await sendMsg({ type: "desktop_arm", safety_mode: e.target.value });
});

function renderLicenseUI(lic) {
  const shell = document.querySelector(".app-shell");
  const brandLogo = document.querySelector(".brand-logo");
  const brandTier = el("brandTierBadge");
  const badge = el("extPlanBadge");
  const desc = el("extPlanDesc");
  const freeRow = el("extLicenseFreeRow");
  const buyRow = el("extBuyRow");
  const proRow = el("extLicenseProRow");
  const keyLbl = el("extLicenseKeyLabel");
  if (!badge) return;
  if (lic && lic.active) {
    const isTeam = lic.plan === "team";
    if (shell) shell.dataset.tier = isTeam ? "team" : "pro";
    if (brandLogo) brandLogo.src = isTeam ? "icons/icon48_studio.png" : "icons/icon48_pro.png";
    if (brandTier) {
      brandTier.textContent = isTeam ? "STUDIO" : "PRO";
      brandTier.classList.remove("hidden");
    }
    badge.textContent = isTeam ? "Studio Active" : "Pro Active";
    badge.style.color = isTeam ? "#7dd3fc" : "#facc15";
    desc.textContent = isTeam
      ? "Commercial 5-PC license active • Up to 5 parallel AI workers & multi-tab cursors unlocked."
      : "Full OS control + up to 5 parallel AI workers & colored virtual cursors unlocked.";
    freeRow.classList.add("hidden");
    if (buyRow) buyRow.classList.add("hidden");
    proRow.classList.remove("hidden");
    keyLbl.textContent = lic.masked_key ? `Key: ${lic.masked_key}` : "Active license";
  } else {
    if (shell) shell.dataset.tier = "free";
    if (brandLogo) brandLogo.src = "icons/icon48.png";
    if (brandTier) brandTier.classList.add("hidden");
    badge.textContent = "Free • 1 AI";
    badge.style.color = "#86efac";
    desc.textContent = "Full OS control is free forever. Pro ($10) unlocks up to 5 parallel AI workers & multi-tab cursors.";
    freeRow.classList.remove("hidden");
    if (buyRow) buyRow.classList.remove("hidden");
    proRow.classList.add("hidden");
  }
}

async function verifyGumroadDirect(key) {
  const products = [
    { id: GUMROAD_PRO_PRODUCT_ID, plan: "pro", label: "Pro Active • Up to 5 Parallel AIs" },
    { id: GUMROAD_TEAM_PRODUCT_ID, plan: "team", label: "Studio Active • Commercial 5-PC" }
  ];
  let lastErr = "Invalid Gumroad license key.";
  for (const p of products) {
    const body = new URLSearchParams({
      product_id: p.id,
      license_key: key,
      increment_uses_count: "true"
    });
    const resp = await fetch("https://api.gumroad.com/v2/licenses/verify", {
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded" },
      body
    });
    const data = await resp.json();
    if (data && data.success === true) {
      const purch = data.purchase || {};
      if (purch.refunded || purch.chargebacked) {
        return { ok: false, error: "This license key has been refunded or revoked." };
      }
      const masked = key.length > 8 ? `${key.slice(0, 4)}••••${key.slice(-4)}` : "••••";
      return {
        ok: true,
        license: { active: true, tier: "pro", plan: p.plan, label: p.label, masked_key: masked }
      };
    }
    if (data && data.message) lastErr = data.message;
  }
  return { ok: false, error: lastErr };
}

el("extActivateProBtn").addEventListener("click", async () => {
  const key = el("extLicenseInput").value.trim();
  if (key.length < 8) {
    showCreatorNote("Paste a valid Gumroad license key first.");
    return;
  }
  const btn = el("extActivateProBtn");
  btn.textContent = "...";
  try {
    let res = null;
    if (currentState.connected) {
      res = await sendMsg({
        type: "run_action",
        actionObj: { action: "ping" },
        source: "extension"
      });
      const cfg = await sendMsg({ type: "get_bootstrap" });
      if (cfg && cfg.ok && cfg.config.token) {
        const resp = await fetch(`http://127.0.0.1:${cfg.config.port}/api/license/activate`, {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-Auth-Token": cfg.config.token },
          body: JSON.stringify({ license_key: key })
        });
        res = await resp.json();
      }
    } else {
      res = await verifyGumroadDirect(key);
    }
    if (res && res.ok && res.license) {
      extLicenseState = res.license;
      await chrome.storage.local.set({ extLicense: extLicenseState });
      el("extLicenseInput").value = "";
      renderLicenseUI(extLicenseState);
      showCreatorNote("VidaPilot Pro unlocked! Up to 5 parallel AI workers enabled.");
    } else {
      showCreatorNote((res && res.error) || "Could not verify license key.");
    }
  } catch (err) {
    showCreatorNote(`Activation error: ${err.message || err}`);
  } finally {
    btn.textContent = "Activate";
  }
});

el("extGetProBtn").addEventListener("click", () => {
  chrome.tabs.create({ url: GUMROAD_PRO_URL });
});

el("extGetTeamBtn").addEventListener("click", () => {
  chrome.tabs.create({ url: GUMROAD_TEAM_URL });
});

el("extDeactivateProBtn").addEventListener("click", async () => {
  extLicenseState = { active: false, tier: "free", label: "Free • 1 AI", masked_key: "" };
  await chrome.storage.local.set({ extLicense: extLicenseState });
  if (currentState.connected) {
    const cfg = await sendMsg({ type: "get_bootstrap" });
    if (cfg && cfg.ok && cfg.config.token) {
      fetch(`http://127.0.0.1:${cfg.config.port}/api/license/deactivate`, {
        method: "POST",
        headers: { "X-Auth-Token": cfg.config.token }
      }).catch(() => {});
    }
  }
  renderLicenseUI(extLicenseState);
});

// Save Advanced Policy & Creator Links
el("savePolicyBtn").addEventListener("click", async () => {
  const safety_mode = el("safetyModeSel").value;
  const desktopDownloadUrl = el("downloadUrlInput").value.trim();
  const supportUrl = el("supportUrlInput").value.trim() || DEFAULT_CREATOR_LINKS.supportUrl;
  const workEmail = el("workEmailInput").value.trim() || DEFAULT_CREATOR_LINKS.workEmail;
  const blockedDomains = el("blockedDomainsInput")
    .value.split("\n")
    .map((s) => s.trim())
    .filter(Boolean);
  creatorLinks = { supportUrl, workEmail };
  el("displayWorkEmail").textContent = workEmail;
  await sendMsg({ type: "save_config", patch: { blockedDomains, desktopDownloadUrl, supportUrl, workEmail } });
  await sendMsg({ type: "desktop_arm", safety_mode });
  el("creatorNote").classList.add("hidden");
  const btn = el("savePolicyBtn");
  btn.textContent = "Saved ✓";
  setTimeout(() => { btn.textContent = "Save Settings"; }, 1600);
});

// Creator Footer: Support Project & Request Custom Tool
function showCreatorNote(msg) {
  const note = el("creatorNote");
  note.textContent = msg;
  note.classList.remove("hidden");
}

el("supportBtn").addEventListener("click", () => {
  const url = String(creatorLinks.supportUrl || "").trim();
  if (!url.startsWith("https://") || url.toLowerCase().includes("yourhandle")) {
    setActiveTab("safety");
    el("advancedDrawer").open = true;
    showCreatorNote("Add your real PayPal.Me or Ko-fi https:// link in Safety → Advanced, then click Save Settings.");
    return;
  }
  el("creatorNote").classList.add("hidden");
  chrome.tabs.create({ url });
});

el("customToolBtn").addEventListener("click", () => {
  el("displayWorkEmail").textContent = creatorLinks.workEmail || DEFAULT_CREATOR_LINKS.workEmail;
  el("customToolCard").classList.toggle("hidden");
  el("creatorNote").classList.add("hidden");
});

el("closeCustomCardBtn").addEventListener("click", () => {
  el("customToolCard").classList.add("hidden");
});

el("copyBriefBtn").addEventListener("click", async () => {
  const email = creatorLinks.workEmail || DEFAULT_CREATOR_LINKS.workEmail;
  const payload = `To: ${email}\nSubject: ${CUSTOM_TOOL_SUBJECT}\n\n${CUSTOM_TOOL_BRIEF}`;
  await navigator.clipboard.writeText(payload);
  const btn = el("copyBriefBtn");
  btn.textContent = "Copied Email & Brief ✓";
  setTimeout(() => { btn.textContent = "Copy Email & Project Brief"; }, 1800);
});

el("openMailtoBtn").addEventListener("click", () => {
  const email = String(creatorLinks.workEmail || "").trim();
  if (!email.includes("@") || email.toLowerCase().includes("your-work-email@example.com")) {
    setActiveTab("safety");
    el("advancedDrawer").open = true;
    showCreatorNote("Set your real work email in Safety → Advanced, then click Save Settings.");
    return;
  }
  const mailtoUrl = `mailto:${email}?subject=${encodeURIComponent(CUSTOM_TOOL_SUBJECT)}&body=${encodeURIComponent(CUSTOM_TOOL_BRIEF)}`;
  window.open(mailtoUrl, "_self");
});

// Push events
chrome.runtime.onMessage.addListener((msg) => {
  if (!msg) return;
  if (msg.type === "desktop_state") {
    renderState(msg.state);
  } else if (msg.type === "pending_browser_approval") {
    if (msg.approval) showApproval("browser", msg.approval);
    else if (activeApproval && activeApproval.kind === "browser") hideApproval();
  } else if (msg.type === "desktop_approval_request") {
    if (msg.approval) showApproval("desktop", msg.approval);
  } else if (msg.type === "panel_log" || msg.type === "desktop_log") {
    appendLog(msg.entry);
  }
});

// Bootstrap
(async () => {
  const boot = await sendMsg({ type: "get_bootstrap" });
  if (!boot || !boot.ok) return;
  el("tokenInput").value = boot.config.token || "";
  el("webChatChk").checked = Boolean(boot.config.webChatAutoDetect);
  el("downloadUrlInput").value = boot.config.desktopDownloadUrl || "";
  creatorLinks = {
    supportUrl: boot.config.supportUrl || DEFAULT_CREATOR_LINKS.supportUrl,
    workEmail: boot.config.workEmail || DEFAULT_CREATOR_LINKS.workEmail
  };
  el("supportUrlInput").value = creatorLinks.supportUrl;
  el("workEmailInput").value = creatorLinks.workEmail;
  el("displayWorkEmail").textContent = creatorLinks.workEmail;
  el("blockedDomainsInput").value = (boot.config.blockedDomains || []).join("\n");
  applyMiniMode(Boolean(boot.config.miniMode), false);
  renderState(boot.desktopState);
  const storedLic = await chrome.storage.local.get({ extLicense: null });
  if (boot.desktopState && boot.desktopState.license && boot.desktopState.license.active) {
    renderLicenseUI(boot.desktopState.license);
  } else if (storedLic && storedLic.extLicense) {
    renderLicenseUI(storedLic.extLicense);
  }
  if (boot.pendingBrowserApproval) showApproval("browser", boot.pendingBrowserApproval);
  (boot.logs || []).forEach(appendLog);
})();
