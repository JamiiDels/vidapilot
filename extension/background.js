// Background Service Worker for AI PC & Browser Bridge (Manifest V3)
// Strictly uses structured JSON RPCs and pre-bundled content script actions.

const DEFAULT_BLOCKED_DOMAINS = [
  "paypal.com",
  "stripe.com",
  "1password.com",
  "bitwarden.com",
  "lastpass.com",
  "chase.com",
  "bankofamerica.com"
];

const DEFAULT_CONFIG = {
  port: 8765,
  token: "",
  autoConnect: true,
  webChatAutoDetect: false,
  desktopDownloadUrl: "",
  miniMode: false,
  // Creator links (Support / Donate & Custom Tool inquiries)
  supportUrl: "https://francisdeliso8.gumroad.com/l/support-vidapilot",
  workEmail: "francisdeliso28@gmail.com",
  blockedDomains: DEFAULT_BLOCKED_DOMAINS
};
const DEFAULT_DESKTOP_PAGE_URL = "https://github.com/JamiiDels/vidapilot/releases/latest";

let ws = null;
let reconnectTimer = null;
let manuallyDisconnected = false;

function detectBrowserName() {
  const ua = (navigator && navigator.userAgent) || "";
  if (ua.includes("Comet")) return "Comet Extension";
  if (ua.includes("Edg/")) return "Edge Extension";
  if (ua.includes("Firefox")) return "Firefox Extension";
  return "Chrome Extension";
}
let lastDesktopState = {
  connected: false,
  armed: false,
  safety_mode: "confirm_risky",
  pending_approvals: [],
  recent_logs: []
};
let pendingBrowserApproval = null;
let extensionLogs = [];

chrome.sidePanel
  .setPanelBehavior({ openPanelOnActionClick: true })
  .catch(() => {});

async function getConfig() {
  const data = await chrome.storage.local.get(DEFAULT_CONFIG);
  return {
    port: Number(data.port) || 8765,
    token: String(data.token || "").trim(),
    autoConnect: Boolean(data.autoConnect),
    webChatAutoDetect: Boolean(data.webChatAutoDetect),
    desktopDownloadUrl: String(data.desktopDownloadUrl || "").trim(),
    miniMode: Boolean(data.miniMode),
    supportUrl: String(data.supportUrl || DEFAULT_CONFIG.supportUrl).trim(),
    workEmail: String(data.workEmail || DEFAULT_CONFIG.workEmail).trim(),
    blockedDomains: Array.isArray(data.blockedDomains)
      ? data.blockedDomains
      : DEFAULT_BLOCKED_DOMAINS
  };
}

function addLocalLog(source, action, target, decision, reason = "") {
  const entry = {
    timestamp: new Date().toISOString().slice(11, 19),
    source,
    action,
    target,
    decision,
    reason
  };
  extensionLogs.push(entry);
  if (extensionLogs.length > 120) {
    extensionLogs = extensionLogs.slice(-120);
  }
  broadcastToPanel({ type: "panel_log", entry });
  if (ws && ws.readyState === WebSocket.OPEN) {
    try {
      ws.send(JSON.stringify({ type: "browser_log", ...entry }));
    } catch (_err) {
      // Ignore transient WS errors
    }
  }
}

function broadcastToPanel(msg) {
  chrome.runtime.sendMessage(msg).catch(() => {});
}

function isUrlBlocked(url, blockedDomains) {
  if (!url) return { blocked: true, reason: "Missing tab URL." };
  const lower = url.toLowerCase();
  const forbiddenSchemes = [
    "chrome://",
    "edge://",
    "comet://",
    "about:",
    "chrome-extension://",
    "comet-extension://",
    "devtools://",
    "view-source:"
  ];
  for (const s of forbiddenSchemes) {
    if (lower.startsWith(s)) {
      return { blocked: true, reason: `Browser internal page (${s}) is protected.` };
    }
  }
  if (
    lower.includes("chromewebstore.google.com") ||
    lower.includes("microsoftedge.microsoft.com/addons")
  ) {
    return { blocked: true, reason: "Browser extension store pages are protected." };
  }
  let host = "";
  try {
    host = new URL(url).hostname.toLowerCase();
  } catch (_err) {
    return { blocked: true, reason: "Invalid tab URL." };
  }
  for (const dom of blockedDomains || []) {
    const clean = String(dom || "").trim().toLowerCase();
    if (!clean) continue;
    if (host === clean || host.endsWith("." + clean)) {
      return { blocked: true, reason: `Domain '${clean}' is on your safety blocklist.` };
    }
  }
  return { blocked: false, reason: "" };
}

// ---------------------------------------------------------------------------
// Desktop Companion WebSocket Management
// ---------------------------------------------------------------------------
function clearReconnect() {
  if (reconnectTimer) {
    clearTimeout(reconnectTimer);
    reconnectTimer = null;
  }
}

function scheduleReconnect(delayMs = 3000) {
  clearReconnect();
  reconnectTimer = setTimeout(async () => {
    const cfg = await getConfig();
    if (cfg.autoConnect && cfg.token) {
      connectWebSocket(cfg);
    }
  }, delayMs);
}

function disconnectWebSocket() {
  manuallyDisconnected = true;
  clearReconnect();
  if (ws) {
    try {
      ws.close();
    } catch (_err) {
      // ignore
    }
    ws = null;
  }
  lastDesktopState.connected = false;
  broadcastToPanel({ type: "desktop_state", state: lastDesktopState });
}

async function connectWebSocket(passedCfg = null) {
  const cfg = passedCfg || (await getConfig());
  if (!cfg.token) {
    lastDesktopState.connected = false;
    broadcastToPanel({ type: "desktop_state", state: lastDesktopState });
    return { ok: false, error: "Pairing token is empty." };
  }

  if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) {
    return { ok: true, alreadyConnected: true };
  }

  manuallyDisconnected = false;
  const wsUrl = `ws://127.0.0.1:${cfg.port}/ws?token=${encodeURIComponent(cfg.token)}`;
  try {
    ws = new WebSocket(wsUrl);
  } catch (err) {
    scheduleReconnect(4000);
    return { ok: false, error: String(err) };
  }

  ws.onopen = () => {
    clearReconnect();
    lastDesktopState.connected = true;
    try {
      ws.send(JSON.stringify({ type: "client_hello", name: detectBrowserName(), kind: "extension", detail: "Browser" }));
    } catch (_err) {
      // Ignore transient send errors
    }
    addLocalLog("ext", "ws_open", `127.0.0.1:${cfg.port}`, "ok", "Connected to Desktop App");
    broadcastToPanel({ type: "desktop_state", state: lastDesktopState });
  };

  ws.onmessage = async (event) => {
    let data;
    try {
      data = JSON.parse(event.data);
    } catch (_err) {
      return;
    }

    if (data.type === "hello" || data.type === "state") {
      lastDesktopState = { ...lastDesktopState, ...data.state, connected: true };
      broadcastToPanel({ type: "desktop_state", state: lastDesktopState });
    } else if (data.type === "emergency_stop") {
      lastDesktopState = { ...lastDesktopState, ...(data.state || {}), armed: false, connected: true };
      pendingBrowserApproval = null;
      addLocalLog("safety", "EMERGENCY_STOP", "all", "stopped", data.reason || "Emergency stop");
      broadcastToPanel({ type: "desktop_state", state: lastDesktopState });
      broadcastToPanel({ type: "pending_browser_approval", approval: null });
    } else if (data.type === "approval_request") {
      broadcastToPanel({ type: "desktop_approval_request", approval: data.approval });
    } else if (data.type === "kicked") {
      manuallyDisconnected = true;
      clearReconnect();
      addLocalLog("ext", "disconnected", "desktop", "ok", data.reason || "Disconnected from VidaPilot Desktop");
    } else if (data.type === "log") {
      broadcastToPanel({ type: "desktop_log", entry: data.entry });
    } else if (data.type === "browser_rpc") {
      const result = await executeBrowserCommand(data.command || {}, "desktop");
      if (ws && ws.readyState === WebSocket.OPEN) {
        ws.send(
          JSON.stringify({
            type: "browser_rpc_result",
            rpc_id: data.rpc_id,
            result
          })
        );
      }
    }
  };

  ws.onclose = (event) => {
    ws = null;
    if (event && event.code === 4001) {
      manuallyDisconnected = true;
    }
    lastDesktopState.connected = false;
    lastDesktopState.armed = false;
    broadcastToPanel({ type: "desktop_state", state: lastDesktopState });
    if (!manuallyDisconnected) {
      scheduleReconnect(3500);
    }
  };

  ws.onerror = () => {
    // onclose will handle reconnect
  };

  return { ok: true };
}

async function callDesktopHttp(path, method = "GET", body = null) {
  const cfg = await getConfig();
  if (!cfg.token && path !== "/health") {
    return { ok: false, error: "Set your Pairing Token first (copy it from the Desktop Safety HUD)." };
  }
  const url = `http://127.0.0.1:${cfg.port}${path}`;
  const headers = { "Content-Type": "application/json" };
  if (cfg.token) headers["X-Auth-Token"] = cfg.token;

  try {
    const resp = await fetch(url, {
      method,
      headers,
      body: body ? JSON.stringify(body) : undefined
    });
    const json = await resp.json();
    if (json && json.state) {
      lastDesktopState = { ...lastDesktopState, ...json.state, connected: true };
      broadcastToPanel({ type: "desktop_state", state: lastDesktopState });
    }
    return json;
  } catch (err) {
    return { ok: false, error: `Desktop app unreachable on 127.0.0.1:${cfg.port}. Start it first.` };
  }
}

// ---------------------------------------------------------------------------
// Pre-bundled Browser DOM Command Executor (Zero remote code!)
// ---------------------------------------------------------------------------
async function getTargetTab(tabId = null) {
  if (tabId) {
    return await chrome.tabs.get(Number(tabId));
  }
  const tabs = await chrome.tabs.query({ active: true, currentWindow: true });
  return tabs[0] || null;
}

async function sendToContentScript(tabId, message) {
  try {
    return await chrome.tabs.sendMessage(tabId, message);
  } catch (_err) {
    // Fallback: inject pre-bundled local content.js into tab and retry
    try {
      await chrome.scripting.executeScript({
        target: { tabId },
        files: ["content.js"]
      });
      return await chrome.tabs.sendMessage(tabId, message);
    } catch (err2) {
      return { ok: false, error: `Could not reach page content script: ${err2.message || err2}` };
    }
  }
}

async function executeBrowserCommand(cmd, source = "panel") {
  const cfg = await getConfig();
  const sub = String(cmd.sub_action || cmd.action || "").toLowerCase();

  if (sub === "list_tabs") {
    const tabs = await chrome.tabs.query({ currentWindow: true });
    const clean = tabs.map((t) => ({
      id: t.id,
      title: t.title,
      url: t.url,
      active: t.active
    }));
    addLocalLog(source, "list_tabs", `${clean.length} tabs`, "ok");
    return { ok: true, tabs: clean };
  }

  if (sub === "open_tab") {
    const targetUrl = String(cmd.url || "");
    if (!targetUrl.startsWith("http://") && !targetUrl.startsWith("https://")) {
      return { ok: false, error: "Only http:// and https:// URLs can be opened." };
    }
    const check = isUrlBlocked(targetUrl, cfg.blockedDomains);
    if (check.blocked) {
      addLocalLog(source, "open_tab", targetUrl, "blocked", check.reason);
      return { ok: false, status: "blocked", error: check.reason };
    }
    const created = await chrome.tabs.create({ url: targetUrl, active: !cmd.background });
    addLocalLog(source, "open_tab", targetUrl, "ok");
    return { ok: true, tab_id: created.id, url: targetUrl, background: Boolean(cmd.background) };
  }

  if (sub === "switch_tab") {
    if (!cmd.tab_id) return { ok: false, error: "Missing tab_id" };
    await chrome.tabs.update(Number(cmd.tab_id), { active: true });
    addLocalLog(source, "switch_tab", String(cmd.tab_id), "ok");
    return { ok: true, tab_id: Number(cmd.tab_id) };
  }

  const tab = await getTargetTab(cmd.tab_id || null);
  if (!tab) return { ok: false, error: "No active browser tab found." };

  const blockCheck = isUrlBlocked(tab.url, cfg.blockedDomains);
  if (blockCheck.blocked) {
    addLocalLog(source, sub, tab.url || "tab", "blocked", blockCheck.reason);
    return { ok: false, status: "blocked", error: blockCheck.reason };
  }

  const resp = await sendToContentScript(tab.id, {
    type: "aipc_dom_command",
    command: {
      sub_action: sub,
      element_id: cmd.element_id,
      text: cmd.text,
      direction: cmd.direction || "down",
      show_badges: cmd.show_badges !== false,
      confirmed: Boolean(cmd.confirmed),
      worker_id: cmd.worker_id || "ai-1",
      worker_label: cmd.worker_label || "AI #1"
    }
  });

  if (resp && resp.status === "needs_confirmation") {
    pendingBrowserApproval = {
      approval_id: `br-${Date.now()}`,
      source,
      command: cmd,
      reason: resp.reason || "Risky browser element detected",
      element_summary: resp.element_summary || "",
      tab_url: tab.url
    };
    addLocalLog(source, sub, `id=${cmd.element_id}`, "confirm", pendingBrowserApproval.reason);
    broadcastToPanel({ type: "pending_browser_approval", approval: pendingBrowserApproval });
    return {
      ok: false,
      status: "pending_approval",
      approval: pendingBrowserApproval,
      error: "Action paused for user confirmation in the Side Panel."
    };
  }

  addLocalLog(
    source,
    sub,
    cmd.element_id ? `id=${cmd.element_id}` : tab.title || "tab",
    resp && resp.ok ? "ok" : "error",
    resp && resp.error ? resp.error : ""
  );
  return resp || { ok: false, error: "Empty response from content script." };
}

// ---------------------------------------------------------------------------
// Unified AI Action Router (handles both browser DOM and desktop PC commands)
// ---------------------------------------------------------------------------
async function routeUnifiedAction(actionObj, source = "panel") {
  const act = String(actionObj.action || "").toLowerCase();
  if (act === "emergency_stop") {
    pendingBrowserApproval = null;
    broadcastToPanel({ type: "pending_browser_approval", approval: null });
    return await callDesktopHttp("/api/emergency_stop", "POST", { reason: actionObj.reason || "Extension Emergency Stop" });
  }
  if (act === "browser_action" || ["scan_elements", "click_by_id", "type_by_id", "scroll_page", "clear_badges", "list_tabs", "open_tab", "switch_tab"].includes(act)) {
    const sub = actionObj.sub_action || act;
    return await executeBrowserCommand({ ...actionObj, sub_action: sub }, source);
  }
  // Forward desktop PC actions (capture_screen, mouse_click, mouse_move, mouse_scroll, keyboard_type, keyboard_hotkey)
  return await callDesktopHttp("/api/action", "POST", { ...actionObj, source });
}

// ---------------------------------------------------------------------------
// Message Handler (Side Panel + Content Script)
// ---------------------------------------------------------------------------
chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  (async () => {
    try {
      if (msg.type === "get_bootstrap") {
        const cfg = await getConfig();
        sendResponse({
          ok: true,
          config: cfg,
          desktopState: lastDesktopState,
          pendingBrowserApproval,
          logs: extensionLogs.slice(-50)
        });
        return;
      }

      if (msg.type === "save_config") {
        const current = await getConfig();
        const updated = { ...current, ...(msg.patch || {}) };
        await chrome.storage.local.set(updated);
        if (msg.reconnect) {
          disconnectWebSocket();
          if (updated.token) {
            await connectWebSocket(updated);
          }
        }
        sendResponse({ ok: true, config: updated });
        return;
      }

      if (msg.type === "connect_desktop") {
        const res = await connectWebSocket();
        sendResponse(res);
        return;
      }

      if (msg.type === "disconnect_desktop") {
        disconnectWebSocket();
        sendResponse({ ok: true });
        return;
      }

      if (msg.type === "download_desktop_app") {
        const cfg = await getConfig();
        const customUrl = String(msg.customUrl || cfg.desktopDownloadUrl || "").trim();
        let targetUrl = chrome.runtime.getURL("downloads/VidaPilot-Desktop-Setup.zip");
        let filename = "VidaPilot-Desktop-Setup.zip";
        let sourceLabel = "bundled";

        if (customUrl) {
          if (!customUrl.startsWith("https://")) {
            sendResponse({ ok: false, error: "Custom hosted installer URL must start with https://" });
            return;
          }
          targetUrl = customUrl;
          sourceLabel = "hosted";
          const maybeName = customUrl.split("/").pop()?.split("?")[0];
          if (maybeName && /\.(exe|msi|zip)$/i.test(maybeName)) {
            filename = maybeName;
          } else {
            await chrome.tabs.create({ url: customUrl });
            addLocalLog("ui", "open_download_page", customUrl, "ok", "Opened hosted download page");
            sendResponse({ ok: true, filename: "Download Page", source: "page", url: customUrl });
            return;
          }
        } else {
          try {
            const check = await fetch(targetUrl, { method: "HEAD" });
            if (!check.ok) throw new Error("Missing bundled archive");
          } catch (_err) {
            await chrome.tabs.create({ url: DEFAULT_DESKTOP_PAGE_URL });
            addLocalLog("ui", "open_download_page", DEFAULT_DESKTOP_PAGE_URL, "ok", "Opened GitHub Releases");
            sendResponse({ ok: true, filename: "VidaPilot Releases Page", source: "page", url: DEFAULT_DESKTOP_PAGE_URL });
            return;
          }
        }

        const downloadId = await chrome.downloads.download({
          url: targetUrl,
          filename,
          saveAs: true
        });
        addLocalLog("ui", "download_app", filename, "ok", `Started (${sourceLabel})`);
        sendResponse({ ok: true, downloadId, filename, source: sourceLabel, url: targetUrl });
        return;
      }

      if (msg.type === "desktop_arm") {
        const res = await callDesktopHttp("/api/arm", "POST", {
          armed: Boolean(msg.armed),
          safety_mode: msg.safety_mode,
          source: "extension"
        });
        sendResponse(res);
        return;
      }

      if (msg.type === "desktop_emergency_stop") {
        pendingBrowserApproval = null;
        broadcastToPanel({ type: "pending_browser_approval", approval: null });
        const res = await callDesktopHttp("/api/emergency_stop", "POST", {
          reason: msg.reason || "Extension Emergency Stop Button"
        });
        sendResponse(res);
        return;
      }

      if (msg.type === "desktop_approval") {
        const res = await callDesktopHttp("/api/approval", "POST", {
          approval_id: msg.approval_id,
          approve: Boolean(msg.approve),
          disarm: Boolean(msg.disarm),
          source: "extension"
        });
        sendResponse(res);
        return;
      }

      if (msg.type === "browser_approval") {
        const current = pendingBrowserApproval;
        pendingBrowserApproval = null;
        broadcastToPanel({ type: "pending_browser_approval", approval: null });
        if (!current) {
          sendResponse({ ok: false, error: "No pending browser approval." });
          return;
        }
        if (!msg.approve) {
          addLocalLog("user", "browser_approval", current.element_summary, "denied", "Denied by user");
          if (msg.disarm) {
            await callDesktopHttp("/api/emergency_stop", "POST", { reason: "User denied risky browser action" });
          }
          sendResponse({ ok: true, approved: false });
          return;
        }
        const execRes = await executeBrowserCommand({ ...current.command, confirmed: true }, "approved");
        sendResponse({ ok: true, approved: true, result: execRes });
        return;
      }

      if (msg.type === "run_action") {
        const res = await routeUnifiedAction(msg.actionObj || {}, msg.source || "panel");
        sendResponse(res);
        return;
      }

      if (msg.type === "webchat_action_detected") {
        const cfg = await getConfig();
        if (!cfg.webChatAutoDetect) {
          sendResponse({ ok: false, ignored: true });
          return;
        }
        addLocalLog("webchat", String(msg.actionObj?.action || "action"), "detected", "queued", "From AI chat tab");
        broadcastToPanel({ type: "webchat_action_queued", actionObj: msg.actionObj, tabTitle: sender?.tab?.title || "" });
        const res = await routeUnifiedAction(msg.actionObj || {}, "webchat");
        sendResponse(res);
        return;
      }

      sendResponse({ ok: false, error: `Unknown message type: ${msg.type}` });
    } catch (err) {
      sendResponse({ ok: false, error: String(err && err.message ? err.message : err) });
    }
  })();
  return true;
});

// Auto-connect on startup if token is already saved
getConfig().then((cfg) => {
  if (cfg.autoConnect && cfg.token) {
    connectWebSocket(cfg);
  }
});
