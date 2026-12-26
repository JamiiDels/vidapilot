// Content Script for AI PC & Browser Bridge (Manifest V3)
// Provides pre-bundled safe DOM actions, Set-of-Mark numbered badges in Shadow DOM,
// strict password-input protection, and optional Web-AI chat action tag detection.

(() => {
  if (window.__AIPC_BRIDGE_CONTENT_LOADED__) return;
  window.__AIPC_BRIDGE_CONTENT_LOADED__ = true;

  const RISKY_REGEX = /\b(delete|remove|pay|buy|checkout|purchase|transfer|send money|confirm order|drop|destroy|submit payment|place order|wire)\b/i;
  const OVERLAY_HOST_ID = "__aipc_bridge_som_overlay__";
  const CURSOR_HOST_ID = "__vidapilot_cursor_overlay__";
  const WORKER_COLORS = ["#facc15", "#38bdf8", "#a78bfa", "#34d399", "#fb7185"];
  const virtualCursors = new Map();
  const INTERACTIVE_SELECTOR = [
    "a[href]",
    "button",
    "input",
    "textarea",
    "select",
    "[role='button']",
    "[role='link']",
    "[role='checkbox']",
    "[role='tab']",
    "[contenteditable='true']"
  ].join(",");

  let elementRegistry = new Map();
  let lastSeenActionTags = new Set();
  let chatObserver = null;

  function ensureOverlayRoot() {
    let host = document.getElementById(OVERLAY_HOST_ID);
    if (!host) {
      host = document.createElement("div");
      host.id = OVERLAY_HOST_ID;
      host.style.position = "fixed";
      host.style.inset = "0";
      host.style.pointerEvents = "none";
      host.style.zIndex = "2147483646";
      host.attachShadow({ mode: "open" });
      document.documentElement.appendChild(host);
    }
    return host.shadowRoot;
  }

  function clearBadges() {
    const host = document.getElementById(OVERLAY_HOST_ID);
    if (host && host.shadowRoot) {
      host.shadowRoot.innerHTML = "";
    }
  }

  function ensureCursorRoot() {
    let host = document.getElementById(CURSOR_HOST_ID);
    if (!host) {
      host = document.createElement("div");
      host.id = CURSOR_HOST_ID;
      host.style.position = "fixed";
      host.style.inset = "0";
      host.style.pointerEvents = "none";
      host.style.zIndex = "2147483647";
      const root = host.attachShadow({ mode: "open" });
      const styleTag = document.createElement("style");
      styleTag.textContent = `
        .vp-cursor {
          position: fixed;
          left: 0;
          top: 0;
          display: flex;
          align-items: flex-start;
          gap: 3px;
          transition: transform 220ms cubic-bezier(0.22, 1, 0.36, 1), opacity 260ms ease;
          pointer-events: none;
          will-change: transform, opacity;
        }
        .vp-cursor-tag {
          margin-top: 14px;
          padding: 2px 7px;
          border-radius: 999px;
          background: rgba(17, 17, 20, 0.94);
          color: #f4f4f5;
          font: 600 11px/1.3 "Segoe UI", system-ui, sans-serif;
          white-space: nowrap;
          box-shadow: 0 3px 10px rgba(0, 0, 0, 0.45);
          border: 1.5px solid var(--vp-color, #facc15);
        }
        .vp-cursor-ring {
          position: fixed;
          width: 24px;
          height: 24px;
          border-radius: 999px;
          border: 2.5px solid var(--vp-color, #facc15);
          transform: translate(-50%, -50%) scale(0.4);
          opacity: 0.95;
          transition: transform 360ms ease-out, opacity 360ms ease-out;
          pointer-events: none;
        }
      `;
      root.appendChild(styleTag);
      document.documentElement.appendChild(host);
    }
    return host.shadowRoot;
  }

  function workerColor(workerId) {
    const s = String(workerId || "ai-1");
    let h = 0;
    for (let i = 0; i < s.length; i++) {
      h = (h * 31 + s.charCodeAt(i)) >>> 0;
    }
    return WORKER_COLORS[h % WORKER_COLORS.length];
  }

  function moveVirtualCursor(workerId, workerLabel, x, y, actionText = "", pulseClick = false) {
    const root = ensureCursorRoot();
    const id = String(workerId || "ai-1");
    const label = String(workerLabel || "AI #1").slice(0, 22);
    const color = workerColor(id);
    const clampedX = Math.max(4, Math.min(window.innerWidth - 16, Number(x) || 40));
    const clampedY = Math.max(4, Math.min(window.innerHeight - 16, Number(y) || 40));

    let entry = virtualCursors.get(id);
    if (!entry || !entry.el.isConnected) {
      const el = document.createElement("div");
      el.className = "vp-cursor";
      el.style.setProperty("--vp-color", color);
      el.style.opacity = "0";
      el.style.transform = `translate3d(${clampedX}px, ${clampedY}px, 0)`;

      const svgNS = "http://www.w3.org/2000/svg";
      const svg = document.createElementNS(svgNS, "svg");
      svg.setAttribute("width", "18");
      svg.setAttribute("height", "18");
      svg.setAttribute("viewBox", "0 0 24 24");
      svg.style.filter = "drop-shadow(0 2px 4px rgba(0,0,0,0.65))";
      const path = document.createElementNS(svgNS, "path");
      path.setAttribute("d", "M4 2L20 11L12.5 13L9.5 21L4 2Z");
      path.setAttribute("fill", color);
      path.setAttribute("stroke", "#09090b");
      path.setAttribute("stroke-width", "1.8");
      path.setAttribute("stroke-linejoin", "round");
      svg.appendChild(path);

      const tag = document.createElement("div");
      tag.className = "vp-cursor-tag";
      el.appendChild(svg);
      el.appendChild(tag);
      root.appendChild(el);

      entry = { el, tag, color, hideTimer: null };
      virtualCursors.set(id, entry);
    }

    entry.tag.textContent = actionText ? `${label} • ${actionText}` : label;
    entry.el.style.opacity = "1";
    entry.el.style.transform = `translate3d(${clampedX}px, ${clampedY}px, 0)`;

    if (pulseClick) {
      const ring = document.createElement("div");
      ring.className = "vp-cursor-ring";
      ring.style.setProperty("--vp-color", color);
      ring.style.left = `${clampedX}px`;
      ring.style.top = `${clampedY}px`;
      root.appendChild(ring);
      requestAnimationFrame(() => {
        ring.style.transform = "translate(-50%, -50%) scale(1.9)";
        ring.style.opacity = "0";
      });
      setTimeout(() => ring.remove(), 420);
    }

    if (entry.hideTimer) clearTimeout(entry.hideTimer);
    entry.hideTimer = setTimeout(() => {
      entry.el.style.opacity = "0";
      setTimeout(() => {
        if (entry.el.style.opacity === "0") {
          entry.el.remove();
          virtualCursors.delete(id);
        }
      }, 300);
    }, 4000);
  }

  function clearCursors() {
    for (const entry of virtualCursors.values()) {
      if (entry.hideTimer) clearTimeout(entry.hideTimer);
      entry.el.remove();
    }
    virtualCursors.clear();
  }

  function isVisibleInViewport(el) {
    const rect = el.getBoundingClientRect();
    if (rect.width < 6 || rect.height < 6) return false;
    if (rect.bottom < 0 || rect.right < 0) return false;
    if (rect.top > window.innerHeight || rect.left > window.innerWidth) return false;
    const style = window.getComputedStyle(el);
    if (style.display === "none" || style.visibility === "hidden" || parseFloat(style.opacity || "1") < 0.05) {
      return false;
    }
    return true;
  }

  function isPasswordField(el) {
    if (!el || el.tagName.toLowerCase() !== "input") return false;
    const type = String(el.getAttribute("type") || "").toLowerCase();
    const ac = String(el.getAttribute("autocomplete") || "").toLowerCase();
    return type === "password" || ac.includes("current-password") || ac.includes("new-password");
  }

  function getElementLabel(el) {
    const parts = [
      el.innerText,
      el.getAttribute("aria-label"),
      el.getAttribute("placeholder"),
      el.getAttribute("title"),
      el.getAttribute("name"),
      el.value
    ];
    for (const p of parts) {
      const s = String(p || "").replace(/\s+/g, " ").trim();
      if (s) return s.slice(0, 70);
    }
    return el.tagName.toLowerCase();
  }

  function isElementRisky(el, label) {
    const tag = el.tagName.toLowerCase();
    const type = String(el.getAttribute("type") || "").toLowerCase();
    if (RISKY_REGEX.test(label)) return true;
    if (tag === "button" && type === "submit") {
      const form = el.closest("form");
      if (form && RISKY_REGEX.test(form.getAttribute("action") || "")) return true;
    }
    return false;
  }

  function flashHighlight(rect, color = "#22c55e") {
    const root = ensureOverlayRoot();
    const ring = document.createElement("div");
    ring.style.position = "fixed";
    ring.style.left = `${Math.max(0, rect.left - 4)}px`;
    ring.style.top = `${Math.max(0, rect.top - 4)}px`;
    ring.style.width = `${rect.width + 8}px`;
    ring.style.height = `${rect.height + 8}px`;
    ring.style.border = `3px solid ${color}`;
    ring.style.borderRadius = "6px";
    ring.style.boxShadow = `0 0 12px ${color}`;
    ring.style.transition = "opacity 350ms ease";
    ring.style.opacity = "1";
    root.appendChild(ring);
    setTimeout(() => {
      ring.style.opacity = "0";
      setTimeout(() => ring.remove(), 380);
    }, 320);
  }

  function scanElements(showBadges = true) {
    clearBadges();
    elementRegistry = new Map();
    const nodes = document.querySelectorAll(INTERACTIVE_SELECTOR);
    const items = [];
    const root = showBadges ? ensureOverlayRoot() : null;

    if (root) {
      const styleTag = document.createElement("style");
      styleTag.textContent = `
        .aipc-badge {
          position: fixed;
          background: #09090b;
          color: #ffe600;
          border: 1.5px solid #ffe600;
          border-radius: 4px;
          font: bold 11px/1 monospace;
          padding: 2px 4px;
          box-shadow: 0 2px 8px rgba(255,230,0,0.35);
        }
        .aipc-badge.risky {
          color: #fef08a;
          border-color: #ef4444;
          background: #7f1d1d;
        }
      `;
      root.appendChild(styleTag);
    }

    let idCounter = 1;
    for (const el of nodes) {
      if (idCounter > 80) break;
      if (isPasswordField(el)) continue; // Hard block: never expose password fields
      if (!isVisibleInViewport(el)) continue;

      const rect = el.getBoundingClientRect();
      const tag = el.tagName.toLowerCase();
      const type = String(el.getAttribute("type") || "").toLowerCase();
      const label = getElementLabel(el);
      const risky = isElementRisky(el, label);
      const id = idCounter++;

      el.setAttribute("data-aipc-id", String(id));
      elementRegistry.set(id, new WeakRef(el));

      items.push({
        id,
        tag,
        type: type || undefined,
        text: label,
        risky
      });

      if (root) {
        const badge = document.createElement("div");
        badge.className = risky ? "aipc-badge risky" : "aipc-badge";
        badge.textContent = `[${id}]`;
        badge.style.left = `${Math.max(2, rect.left - 2)}px`;
        badge.style.top = `${Math.max(2, rect.top - 14)}px`;
        root.appendChild(badge);
      }
    }

    return {
      ok: true,
      url: location.href,
      title: document.title,
      count: items.length,
      elements: items
    };
  }

  function resolveElement(elementId) {
    const id = Number(elementId);
    const ref = elementRegistry.get(id);
    if (ref) {
      const el = ref.deref();
      if (el && el.isConnected) return el;
    }
    return document.querySelector(`[data-aipc-id="${id}"]`);
  }

  function clickById(elementId, confirmed = false, workerId = "ai-1", workerLabel = "AI #1") {
    const el = resolveElement(elementId);
    if (!el) return { ok: false, error: `Element [${elementId}] not found. Run scan_elements first.` };
    if (isPasswordField(el)) {
      return { ok: false, status: "blocked", error: "Password fields are strictly blocked." };
    }
    const label = getElementLabel(el);
    const risky = isElementRisky(el, label);
    if (risky && !confirmed) {
      const r0 = el.getBoundingClientRect();
      moveVirtualCursor(workerId, workerLabel, r0.left + r0.width / 2, r0.top + r0.height / 2, "Needs OK", false);
      flashHighlight(r0, "#ef4444");
      return {
        ok: false,
        status: "needs_confirmation",
        reason: `Risky element detected: "${label}"`,
        element_summary: `[${elementId}] <${el.tagName.toLowerCase()}> ${label}`
      };
    }

    el.scrollIntoView({ behavior: "instant", block: "center" });
    const rect = el.getBoundingClientRect();
    moveVirtualCursor(workerId, workerLabel, rect.left + rect.width / 2, rect.top + rect.height / 2, "Click", true);
    flashHighlight(rect, workerColor(workerId));
    el.focus({ preventScroll: true });
    el.click();
    return { ok: true, clicked_id: Number(elementId), text: label, worker_id: workerId };
  }

  function typeById(elementId, text, confirmed = false, workerId = "ai-1", workerLabel = "AI #1") {
    const el = resolveElement(elementId);
    if (!el) return { ok: false, error: `Element [${elementId}] not found. Run scan_elements first.` };
    if (isPasswordField(el)) {
      return { ok: false, status: "blocked", error: "Password fields are strictly blocked." };
    }
    const label = getElementLabel(el);
    const risky = isElementRisky(el, label);
    if (risky && !confirmed) {
      const r0 = el.getBoundingClientRect();
      moveVirtualCursor(workerId, workerLabel, r0.left + r0.width / 2, r0.top + r0.height / 2, "Needs OK", false);
      flashHighlight(r0, "#ef4444");
      return {
        ok: false,
        status: "needs_confirmation",
        reason: `Risky input field detected: "${label}"`,
        element_summary: `[${elementId}] <${el.tagName.toLowerCase()}> ${label}`
      };
    }

    el.scrollIntoView({ behavior: "instant", block: "center" });
    const rect = el.getBoundingClientRect();
    moveVirtualCursor(workerId, workerLabel, rect.left + Math.min(28, rect.width / 2), rect.top + rect.height / 2, "Typing", false);
    flashHighlight(rect, workerColor(workerId));
    el.focus({ preventScroll: true });

    const valueStr = String(text ?? "");
    if (el.isContentEditable) {
      el.textContent = valueStr;
      el.dispatchEvent(new InputEvent("input", { bubbles: true, data: valueStr }));
    } else {
      const proto = el.tagName.toLowerCase() === "textarea"
        ? HTMLTextAreaElement.prototype
        : HTMLInputElement.prototype;
      const setter = Object.getOwnPropertyDescriptor(proto, "value")?.set;
      if (setter) {
        setter.call(el, valueStr);
      } else {
        el.value = valueStr;
      }
      el.dispatchEvent(new Event("input", { bubbles: true }));
      el.dispatchEvent(new Event("change", { bubbles: true }));
    }
    return { ok: true, typed_id: Number(elementId), length: valueStr.length, worker_id: workerId };
  }

  function scrollPage(direction = "down", workerId = "ai-1", workerLabel = "AI #1") {
    const amount = Math.round(window.innerHeight * 0.72);
    const dy = String(direction).toLowerCase() === "up" ? -amount : amount;
    moveVirtualCursor(
      workerId,
      workerLabel,
      window.innerWidth * 0.5,
      dy > 0 ? window.innerHeight * 0.72 : window.innerHeight * 0.28,
      dy > 0 ? "Scroll ↓" : "Scroll ↑",
      false
    );
    window.scrollBy({ top: dy, behavior: "smooth" });
    return { ok: true, direction, scroll_y: window.scrollY, worker_id: workerId };
  }

  // ---------------------------------------------------------------------------
  // Optional Web-AI Chat Bridge (detects <ai_pc_action>{...}</ai_pc_action>)
  // ---------------------------------------------------------------------------
  function inspectTextForActionTags(text) {
    if (!text || !text.includes("<ai_pc_action>")) return;
    const regex = /<ai_pc_action>\s*([\s\S]*?)\s*<\/ai_pc_action>/g;
    let match;
    while ((match = regex.exec(text)) !== null) {
      const rawJson = match[1].trim();
      if (!rawJson || lastSeenActionTags.has(rawJson)) continue;
      lastSeenActionTags.add(rawJson);
      try {
        const actionObj = JSON.parse(rawJson);
        if (actionObj && typeof actionObj === "object" && actionObj.action) {
          chrome.runtime.sendMessage({ type: "webchat_action_detected", actionObj }).catch(() => {});
        }
      } catch (_err) {
        // Ignore malformed partial streaming JSON until tag closes cleanly
        lastSeenActionTags.delete(rawJson);
      }
    }
  }

  function startChatObserver() {
    if (chatObserver) return;
    const supportedHosts = ["chatgpt.com", "chat.openai.com", "gemini.google.com", "claude.ai"];
    const host = location.hostname.toLowerCase();
    if (!supportedHosts.some((h) => host === h || host.endsWith("." + h))) return;

    let timer = null;
    chatObserver = new MutationObserver(() => {
      if (timer) clearTimeout(timer);
      timer = setTimeout(() => {
        chrome.storage.local.get({ webChatAutoDetect: false }).then((cfg) => {
          if (!cfg.webChatAutoDetect) return;
          const tailText = (document.body?.innerText || "").slice(-5000);
          inspectTextForActionTags(tailText);
        });
      }, 600);
    });
    chatObserver.observe(document.documentElement, {
      childList: true,
      subtree: true,
      characterData: true
    });
  }

  startChatObserver();

  // ---------------------------------------------------------------------------
  // Message Listener from Background Service Worker
  // ---------------------------------------------------------------------------
  chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
    if (!msg || msg.type !== "aipc_dom_command") return false;
    const cmd = msg.command || {};
    const sub = String(cmd.sub_action || "").toLowerCase();
    const workerId = String(cmd.worker_id || "ai-1");
    const workerLabel = String(cmd.worker_label || "AI #1");
    let result;
    if (sub === "scan_elements") {
      result = scanElements(cmd.show_badges !== false);
    } else if (sub === "click_by_id") {
      result = clickById(cmd.element_id, Boolean(cmd.confirmed), workerId, workerLabel);
    } else if (sub === "type_by_id") {
      result = typeById(cmd.element_id, cmd.text, Boolean(cmd.confirmed), workerId, workerLabel);
    } else if (sub === "scroll_page") {
      result = scrollPage(cmd.direction || "down", workerId, workerLabel);
    } else if (sub === "clear_badges") {
      clearBadges();
      result = { ok: true };
    } else if (sub === "clear_cursors") {
      clearCursors();
      result = { ok: true };
    } else {
      result = { ok: false, error: `Unsupported DOM action: ${sub}` };
    }
    sendResponse(result);
    return true;
  });
})();
