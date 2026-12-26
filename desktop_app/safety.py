"""Multi-layer safety engine for AI PC & Browser Bridge.

Provides:
- Pairing token persistence & config management (desktop_app/config.json)
- Disarmed-by-default execution state
- Hardware kill-switch monitor thread (F12, Ctrl+Alt+S, top-left corner slam)
- Sensitive foreground window blocklist
- Dangerous command / hotkey classifier & pending confirmation queue
- Rate limiting & JSONL audit logging
"""

from __future__ import annotations

import collections
import ctypes
from ctypes import wintypes
import datetime as dt
import json
import os
import re
import secrets
import threading
import time
import uuid
from pathlib import Path
from typing import Callable, Deque, Dict, List, Optional, Tuple

from .paths import get_data_dir


DEFAULT_BLOCKED_WINDOWS = [
    "1password",
    "bitwarden",
    "keepass",
    "lastpass",
    "windows security",
    "credential manager",
    "registry editor",
    "task manager",
    "bank",
    "paypal",
    "stripe checkout",
]

DEFAULT_TERMINAL_WINDOWS = [
    "powershell",
    "command prompt",
    "cmd.exe",
    "windows terminal",
    "bash",
    "wsl",
    "git bash",
]

DANGEROUS_HOTKEYS = {
    "alt+f4",
    "win+r",
    "ctrl+alt+del",
    "ctrl+alt+delete",
    "shift+delete",
    "shift+del",
    "delete",
    "ctrl+shift+esc",
    "alt+tab",
}

DANGEROUS_TEXT_PATTERNS = [
    r"\brm\s+-",
    r"\bdel\s+",
    r"\bremove-item\b",
    r"\bformat\s+",
    r"\breg\s+(add|delete|import)\b",
    r"\bnet\s+user\b",
    r"\binvoke-webrequest\b",
    r"\bcurl\s+",
    r"\bpowershell\b",
    r"\bcmd\.exe\b",
    r"\bshutdown\b",
    r"\bwmic\b",
    r"\bdiskpart\b",
]

VALID_SAFETY_MODES = (
    "observe_only",
    "confirm_all",
    "confirm_risky",
    "autonomous_safe",
)

VISION_PRESETS = {
    "eco": {
        "max_width": 1024,
        "jpeg_quality": 60,
        "min_interval_ms": 180,
        "label": "Eco • Cheap",
        "desc": "1024px JPEG 60 • ~60% smaller screenshots & faster clicks",
    },
    "balanced": {
        "max_width": 1280,
        "jpeg_quality": 72,
        "min_interval_ms": 260,
        "label": "Balanced",
        "desc": "1280px JPEG 72 • sharp balance of clarity and token cost",
    },
    "crisp": {
        "max_width": 1600,
        "jpeg_quality": 85,
        "min_interval_ms": 350,
        "label": "Crisp",
        "desc": "1600px JPEG 85 • max detail for tiny UI text",
    },
}

DEFAULT_AI_GUIDELINES = (
    "- Inside Chrome/Edge/Comet, ALWAYS use browser_dom_action (scan_elements -> click_by_id/type_by_id) before taking screenshots.\n"
    "- On native Windows desktop apps, call scan_desktop_ui first to get clickable button/input coordinates as cheap text instead of full screenshots.\n"
    "- Use batch_actions to combine up to 6 simple clicks/typing steps into ONE turn to save tokens and time.\n"
    "- Use region crops or if_changed=true on capture_screen when checking a dialog or confirming an action.\n"
    "- Prefer keyboard shortcuts (Ctrl+L, Ctrl+T, Tab, Enter) over clicking tiny toolbar icons.\n"
    "- Never read passwords, click ads, or bypass confirmation prompts."
)

READ_ONLY_ACTIONS = {"status", "ping"}
INPUT_ACTIONS = {
    "mouse_click",
    "mouse_move",
    "mouse_scroll",
    "keyboard_type",
    "keyboard_hotkey",
}
CAPTURE_ACTIONS = {"capture_screen", "scan_desktop_ui"}
BROWSER_ACTIONS = {"browser_action"}

# Win32 virtual key codes
VK_F12 = 0x7B
VK_CONTROL = 0x11
VK_MENU = 0x12  # Alt
VK_S = 0x53


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


def _default_get_foreground_window_title() -> str:
    """Return the active Win32 foreground window title."""
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return ""
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        return buf.value or ""
    except Exception:
        return ""


def _default_get_cursor_pos() -> Tuple[int, int]:
    """Return current physical cursor position on Windows."""
    try:
        pt = _POINT()
        if ctypes.windll.user32.GetCursorPos(ctypes.byref(pt)):
            return int(pt.x), int(pt.y)
    except Exception:
        pass
    return -1, -1


def _normalize_hotkey(hotkey: str) -> str:
    parts = [p.strip().lower() for p in hotkey.split("+") if p.strip()]
    aliases = {
        "control": "ctrl",
        "command": "win",
        "meta": "win",
        "super": "win",
        "windows": "win",
        "return": "enter",
        "escape": "esc",
        "del": "delete",
    }
    normalized = [aliases.get(p, p) for p in parts]
    # Canonical ordering for modifier keys
    order = {"ctrl": 0, "alt": 1, "shift": 2, "win": 3}
    mods = sorted([p for p in normalized if p in order], key=lambda k: order[k])
    keys = [p for p in normalized if p not in order]
    return "+".join(mods + keys)


class SafetyManager:
    """Centralized safety policy, kill-switch monitor, and audit logger."""

    def __init__(
        self,
        base_dir: Optional[Path] = None,
        config_path: Optional[Path] = None,
        audit_log_path: Optional[Path] = None,
        window_title_provider: Optional[Callable[[], str]] = None,
        cursor_pos_provider: Optional[Callable[[], Tuple[int, int]]] = None,
        start_monitor: bool = True,
    ) -> None:
        self.base_dir = Path(base_dir) if base_dir else get_data_dir()
        self.config_path = Path(config_path) if config_path else self.base_dir / "config.json"
        self.audit_log_path = (
            Path(audit_log_path) if audit_log_path else self.base_dir / "audit_log.jsonl"
        )

        self._window_title_provider = window_title_provider or _default_get_foreground_window_title
        self._cursor_pos_provider = cursor_pos_provider or _default_get_cursor_pos

        self._lock = threading.RLock()
        self.config = self._load_or_create_config()

        # Always start disarmed on launch for safety.
        self.armed: bool = False
        self.safety_mode: str = self.config.get("safety_mode", "confirm_risky")
        if self.safety_mode not in VALID_SAFETY_MODES:
            self.safety_mode = "confirm_risky"
        self.vision_preset: str = str(self.config.get("vision_preset", "eco")).lower()
        if self.vision_preset not in VISION_PRESETS:
            self.vision_preset = "eco"
        self.ai_guidelines: str = str(self.config.get("ai_guidelines") or DEFAULT_AI_GUIDELINES)
        self.auto_start_on_prompt: bool = bool(self.config.get("auto_start_on_prompt", False))
        self.turbo_mode: bool = bool(self.config.get("turbo_mode", False))
        self.pinned: bool = bool(self.config.get("pinned", True))
        raw_view_mode = str(self.config.get("view_mode", "full")).lower()
        self.view_mode: str = raw_view_mode if raw_view_mode in ("full", "mini") else "full"
        self.min_action_interval_ms: int = int(
            80 if self.turbo_mode else self.config.get("min_action_interval_ms", VISION_PRESETS[self.vision_preset]["min_interval_ms"])
        )
        self.blocked_windows: List[str] = list(
            self.config.get("blocked_windows", DEFAULT_BLOCKED_WINDOWS)
        )
        self.terminal_windows: List[str] = list(
            self.config.get("terminal_windows", DEFAULT_TERMINAL_WINDOWS)
        )
        self.token: str = str(self.config["token"])

        self._last_input_ts: float = 0.0
        self._last_stop_reason: str = ""
        self._pending_approvals: Dict[str, dict] = {}
        self._recent_logs: Deque[dict] = collections.deque(maxlen=200)

        self._emergency_callbacks: List[Callable[[str], None]] = []
        self._state_callbacks: List[Callable[[dict], None]] = []
        self._log_callbacks: List[Callable[[dict], None]] = []

        self._stop_event = threading.Event()
        self._monitor_thread: Optional[threading.Thread] = None
        if start_monitor:
            self.start_kill_switch_monitor()

    def _load_or_create_config(self) -> dict:
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        if self.config_path.exists():
            try:
                data = json.loads(self.config_path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and data.get("token"):
                    data.setdefault("safety_mode", "confirm_risky")
                    data.setdefault("vision_preset", "eco")
                    data.setdefault("ai_guidelines", DEFAULT_AI_GUIDELINES)
                    data.setdefault("auto_start_on_prompt", False)
                    data.setdefault("turbo_mode", False)
                    data.setdefault("pinned", True)
                    data.setdefault("view_mode", "full")
                    data.setdefault("min_action_interval_ms", VISION_PRESETS["eco"]["min_interval_ms"])
                    data.setdefault("blocked_windows", list(DEFAULT_BLOCKED_WINDOWS))
                    data.setdefault("terminal_windows", list(DEFAULT_TERMINAL_WINDOWS))
                    return data
            except Exception:
                pass

        data = {
            "token": secrets.token_hex(16),
            "safety_mode": "confirm_risky",
            "vision_preset": "eco",
            "ai_guidelines": DEFAULT_AI_GUIDELINES,
            "auto_start_on_prompt": False,
            "turbo_mode": False,
            "pinned": True,
            "view_mode": "full",
            "min_action_interval_ms": VISION_PRESETS["eco"]["min_interval_ms"],
            "blocked_windows": list(DEFAULT_BLOCKED_WINDOWS),
            "terminal_windows": list(DEFAULT_TERMINAL_WINDOWS),
        }
        self._save_config(data)
        return data

    def _save_config(self, data: Optional[dict] = None) -> None:
        payload = data if data is not None else {
            "token": self.token,
            "safety_mode": self.safety_mode,
            "vision_preset": self.vision_preset,
            "ai_guidelines": self.ai_guidelines,
            "auto_start_on_prompt": self.auto_start_on_prompt,
            "turbo_mode": self.turbo_mode,
            "pinned": self.pinned,
            "view_mode": self.view_mode,
            "min_action_interval_ms": self.min_action_interval_ms,
            "blocked_windows": self.blocked_windows,
            "terminal_windows": self.terminal_windows,
        }
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        self.config_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    # ------------------------------------------------------------------
    # Callbacks
    # ------------------------------------------------------------------
    def on_emergency_stop(self, cb: Callable[[str], None]) -> None:
        self._emergency_callbacks.append(cb)

    def on_state_change(self, cb: Callable[[dict], None]) -> None:
        self._state_callbacks.append(cb)

    def on_log(self, cb: Callable[[dict], None]) -> None:
        self._log_callbacks.append(cb)

    def _emit_state(self) -> None:
        snap = self.get_state()
        for cb in list(self._state_callbacks):
            try:
                cb(snap)
            except Exception:
                pass

    # ------------------------------------------------------------------
    # Hardware Kill-Switch Monitor
    # ------------------------------------------------------------------
    def start_kill_switch_monitor(self) -> None:
        if self._monitor_thread and self._monitor_thread.is_alive():
            return
        self._stop_event.clear()
        self._monitor_thread = threading.Thread(
            target=self._kill_switch_loop, name="KillSwitchMonitor", daemon=True
        )
        self._monitor_thread.start()

    def stop_kill_switch_monitor(self) -> None:
        self._stop_event.set()
        if self._monitor_thread and self._monitor_thread.is_alive():
            self._monitor_thread.join(timeout=0.5)

    def _kill_switch_loop(self) -> None:
        user32 = getattr(getattr(ctypes, "windll", None), "user32", None)
        while not self._stop_event.is_set():
            try:
                if self.armed:
                    # 1. Check F12 or Ctrl+Alt+S
                    if user32 is not None:
                        f12_down = (user32.GetAsyncKeyState(VK_F12) & 0x8000) != 0
                        ctrl_down = (user32.GetAsyncKeyState(VK_CONTROL) & 0x8000) != 0
                        alt_down = (user32.GetAsyncKeyState(VK_MENU) & 0x8000) != 0
                        s_down = (user32.GetAsyncKeyState(VK_S) & 0x8000) != 0
                        if f12_down:
                            self.emergency_stop("Hardware Panic Hotkey (F12)")
                            time.sleep(0.4)
                            continue
                        if ctrl_down and alt_down and s_down:
                            self.emergency_stop("Hardware Panic Hotkey (Ctrl+Alt+S)")
                            time.sleep(0.4)
                            continue

                    # 2. Check top-left corner slam failsafe (x <= 5, y <= 5)
                    x, y = self._cursor_pos_provider()
                    if 0 <= x <= 5 and 0 <= y <= 5:
                        self.emergency_stop("Corner Failsafe (0,0)")
                        time.sleep(0.4)
                        continue
            except Exception:
                pass
            time.sleep(0.03)

    # ------------------------------------------------------------------
    # State controls
    # ------------------------------------------------------------------
    def verify_token(self, candidate: Optional[str]) -> bool:
        if not candidate:
            return False
        return secrets.compare_digest(str(candidate), self.token)

    def regenerate_token(self) -> str:
        with self._lock:
            self.token = secrets.token_hex(16)
            self._save_config()
            self.log_event("gui", "regenerate_token", "pairing_token", "ok", "Pairing token rotated")
        self._emit_state()
        return self.token

    def set_armed(self, armed: bool, source: str = "user") -> dict:
        with self._lock:
            self.armed = bool(armed)
            if not self.armed:
                self._pending_approvals.clear()
            else:
                self._last_stop_reason = ""
            self.log_event(
                source,
                "set_armed",
                "armed" if self.armed else "disarmed",
                "ok",
                f"Controller {'ARMED' if self.armed else 'DISARMED'} by {source}",
            )
        self._emit_state()
        return self.get_state()

    def set_safety_mode(self, mode: str, source: str = "user") -> dict:
        if mode not in VALID_SAFETY_MODES:
            raise ValueError(f"Invalid safety mode: {mode}. Expected one of {VALID_SAFETY_MODES}")
        with self._lock:
            self.safety_mode = mode
            self._save_config()
            self.log_event(source, "set_safety_mode", mode, "ok", f"Safety mode set to {mode}")
        self._emit_state()
        return self.get_state()

    def set_blocked_windows(self, patterns: List[str], source: str = "user") -> dict:
        cleaned = [p.strip().lower() for p in patterns if p and p.strip()]
        with self._lock:
            self.blocked_windows = cleaned
            self._save_config()
            self.log_event(
                source,
                "set_blocked_windows",
                f"{len(cleaned)} rules",
                "ok",
                "Updated blocked window patterns",
            )
        self._emit_state()
        return self.get_state()

    def set_vision_preset(self, preset: str, source: str = "user") -> dict:
        key = str(preset or "").strip().lower()
        if key not in VISION_PRESETS:
            raise ValueError(f"Invalid vision preset: {preset}. Expected one of {tuple(VISION_PRESETS)}")
        with self._lock:
            self.vision_preset = key
            self.turbo_mode = False
            self.min_action_interval_ms = int(VISION_PRESETS[key]["min_interval_ms"])
            self._save_config()
            self.log_event(source, "set_vision_preset", key, "ok", VISION_PRESETS[key]["desc"])
        self._emit_state()
        return self.get_state()

    def set_turbo_mode(self, enabled: bool, source: str = "gui") -> dict:
        with self._lock:
            self.turbo_mode = bool(enabled)
            self.min_action_interval_ms = (
                80 if self.turbo_mode else int(VISION_PRESETS[self.vision_preset]["min_interval_ms"])
            )
            self._save_config()
            self.log_event(
                source,
                "set_turbo_mode",
                "on" if self.turbo_mode else "off",
                "ok",
                f"Turbo speed {'80ms ENABLED' if self.turbo_mode else 'DISABLED'}",
            )
        self._emit_state()
        return self.get_state()

    def set_ai_guidelines(self, text: str, source: str = "user") -> dict:
        clean = str(text or "").strip() or DEFAULT_AI_GUIDELINES
        with self._lock:
            self.ai_guidelines = clean
            self._save_config()
            self.log_event(source, "set_ai_guidelines", "rules", "ok", "Updated AI guidelines")
        self._emit_state()
        return self.get_state()

    def set_auto_start_on_prompt(self, enabled: bool, source: str = "user") -> dict:
        with self._lock:
            self.auto_start_on_prompt = bool(enabled)
            self._save_config()
            self.log_event(
                source,
                "set_auto_start",
                "on" if self.auto_start_on_prompt else "off",
                "ok",
                f"Auto-start on AI prompt {'ENABLED' if self.auto_start_on_prompt else 'DISABLED'}",
            )
        self._emit_state()
        return self.get_state()

    def set_ui_prefs(
        self,
        pinned: Optional[bool] = None,
        view_mode: Optional[str] = None,
        source: str = "gui",
    ) -> dict:
        with self._lock:
            changed = False
            if pinned is not None:
                self.pinned = bool(pinned)
                changed = True
            if view_mode is not None:
                vm = str(view_mode).strip().lower()
                if vm not in ("full", "mini"):
                    raise ValueError(f"Invalid view_mode: {view_mode}. Expected 'full' or 'mini'.")
                self.view_mode = vm
                changed = True
            if changed:
                self._save_config()
                self.log_event(
                    source,
                    "set_ui_prefs",
                    f"pinned={self.pinned},view_mode={self.view_mode}",
                    "ok",
                    "Updated UI preferences",
                )
        if changed:
            self._emit_state()
        return self.get_state()

    def emergency_stop(
        self,
        reason: str = "Manual Emergency Stop",
        reset_auto_start: bool = True,
    ) -> dict:
        with self._lock:
            self.armed = False
            if reset_auto_start:
                self.auto_start_on_prompt = False
            self._last_stop_reason = reason
            cancelled = list(self._pending_approvals.keys())
            self._pending_approvals.clear()
            self._save_config()
            self.log_event("safety", "EMERGENCY_STOP", "all", "stopped", reason)

        for cb in list(self._emergency_callbacks):
            try:
                cb(reason)
            except Exception:
                pass
        self._emit_state()
        return {
            "ok": True,
            "armed": False,
            "reason": reason,
            "cancelled_approvals": cancelled,
        }

    # ------------------------------------------------------------------
    # Window / Risk Evaluation
    # ------------------------------------------------------------------
    def get_foreground_window_title(self) -> str:
        try:
            return self._window_title_provider() or ""
        except Exception:
            return ""

    def is_window_blocked(self, window_title: Optional[str] = None) -> Tuple[bool, str]:
        title = (window_title if window_title is not None else self.get_foreground_window_title()).lower()
        if not title:
            return False, ""
        for pattern in self.blocked_windows:
            pat = pattern.strip().lower()
            if pat and pat in title:
                return True, pattern
        return False, ""

    def is_terminal_window(self, window_title: Optional[str] = None) -> bool:
        title = (window_title if window_title is not None else self.get_foreground_window_title()).lower()
        return any(t in title for t in self.terminal_windows)

    def _find_risk_reason(self, action_dict: dict, window_title: str) -> Optional[str]:
        if action_dict.get("requires_confirmation"):
            return action_dict.get("confirmation_reason") or "Action flagged as requiring confirmation"

        action = str(action_dict.get("action", "")).lower()
        if self.safety_mode == "confirm_all" and action in (INPUT_ACTIONS | BROWSER_ACTIONS):
            return "Safety mode is confirm_all"

        if self.safety_mode != "confirm_risky":
            return None

        if action == "keyboard_hotkey":
            norm = _normalize_hotkey(str(action_dict.get("hotkey", "")))
            if norm in DANGEROUS_HOTKEYS:
                return f"High-risk hotkey: {norm}"
            if norm == "enter" and self.is_terminal_window(window_title):
                return f"Pressing Enter inside terminal window: {window_title}"

        if action == "keyboard_type":
            text = str(action_dict.get("text", ""))
            for pat in DANGEROUS_TEXT_PATTERNS:
                if re.search(pat, text, flags=re.IGNORECASE):
                    return f"Dangerous command pattern detected: {pat}"
            if self.is_terminal_window(window_title):
                return f"Typing into terminal window: {window_title}"

        if action == "browser_action":
            sub = str(action_dict.get("sub_action", "")).lower()
            if sub in {"click_by_id", "type_by_id"} and action_dict.get("risky"):
                return "Risky browser element (e.g. submit/delete/pay)"

        return None

    def evaluate_action(self, action_dict: dict, source: str = "ai") -> dict:
        """Evaluate whether an action is allowed, blocked, or needs human approval.

        Returns dict with:
          decision: "allow" | "block" | "confirm"
          reason: str
          window_title: str
        """
        action = str(action_dict.get("action", "")).lower()
        is_preview = bool(action_dict.get("preview", False))
        window_title = self.get_foreground_window_title()

        # Always permit read-only status checks
        if action in READ_ONLY_ACTIONS:
            return {"decision": "allow", "reason": "Read-only action", "window_title": window_title}

        # Emergency stop is always allowed
        if action == "emergency_stop":
            return {"decision": "allow", "reason": "Emergency stop", "window_title": window_title}

        # Local GUI preview bypasses armed requirement (never sends input)
        if action in CAPTURE_ACTIONS and is_preview and source == "gui":
            blocked, pat = self.is_window_blocked(window_title)
            if blocked:
                return {
                    "decision": "block",
                    "reason": f"Blocked: active window matches sensitive blocklist ({pat})",
                    "window_title": window_title,
                }
            return {"decision": "allow", "reason": "Local GUI preview", "window_title": window_title}

        # Armed check for all external AI actions (including screen capture!)
        with self._lock:
            armed = self.armed
            mode = self.safety_mode

        if not armed:
            return {
                "decision": "block",
                "reason": "Controller is DISARMED. Arm the Safety HUD before allowing AI control.",
                "window_title": window_title,
            }

        # Sensitive foreground window blocklist (blocks capture AND input!)
        blocked, pat = self.is_window_blocked(window_title)
        if blocked and action in (CAPTURE_ACTIONS | INPUT_ACTIONS):
            return {
                "decision": "block",
                "reason": f"Blocked: active window matches sensitive blocklist ({pat})",
                "window_title": window_title,
            }

        # Observe-only blocks all input / mutating browser actions
        if mode == "observe_only":
            if action in CAPTURE_ACTIONS:
                return {"decision": "allow", "reason": "Observe-only capture", "window_title": window_title}
            if action in BROWSER_ACTIONS and str(action_dict.get("sub_action", "")).lower() in {
                "scan_elements",
                "list_tabs",
                "clear_badges",
            }:
                return {"decision": "allow", "reason": "Observe-only browser scan", "window_title": window_title}
            return {
                "decision": "block",
                "reason": "Safety mode is observe_only; input actions are disabled.",
                "window_title": window_title,
            }

        # Rate limit consecutive physical input actions
        if action in INPUT_ACTIONS:
            now_mono = time.monotonic()
            with self._lock:
                elapsed_ms = (now_mono - self._last_input_ts) * 1000.0
                if self._last_input_ts > 0 and elapsed_ms < self.min_action_interval_ms:
                    wait_ms = int(self.min_action_interval_ms - elapsed_ms)
                    return {
                        "decision": "block",
                        "reason": f"Rate limited: wait {wait_ms} ms between input actions.",
                        "window_title": window_title,
                    }

        # Risk classification
        risk_reason = self._find_risk_reason(action_dict, window_title)
        if risk_reason:
            return {"decision": "confirm", "reason": risk_reason, "window_title": window_title}

        return {"decision": "allow", "reason": "Policy check passed", "window_title": window_title}

    def get_input_cooldown_ms(self) -> int:
        """Return remaining cooldown ms before the next physical input action (0 if ready)."""
        with self._lock:
            if self._last_input_ts <= 0 or self.min_action_interval_ms <= 0:
                return 0
            elapsed_ms = (time.monotonic() - self._last_input_ts) * 1000.0
            remaining = self.min_action_interval_ms - elapsed_ms
            return max(0, int(remaining + 0.999)) if remaining > 0 else 0

    def mark_input_executed(self) -> None:
        with self._lock:
            self._last_input_ts = time.monotonic()

    # ------------------------------------------------------------------
    # Pending confirmation queue
    # ------------------------------------------------------------------
    def create_pending_approval(
        self, action_dict: dict, reason: str, window_title: str, source: str = "ai"
    ) -> dict:
        approval_id = uuid.uuid4().hex[:12]
        now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
        record = {
            "approval_id": approval_id,
            "action": str(action_dict.get("action", "")),
            "details": {
                k: v
                for k, v in action_dict.items()
                if k not in {"token", "image_b64", "preview"}
            },
            "reason": reason,
            "window_title": window_title,
            "source": source,
            "created_at": now_iso,
            "expires_at_epoch": time.time() + 60.0,
        }
        with self._lock:
            self._pending_approvals[approval_id] = record
            self.log_event(
                source,
                record["action"],
                self._summarize_target(action_dict),
                "pending_approval",
                reason,
                window_title=window_title,
            )
        self._emit_state()
        return record

    def pop_pending_approval(self, approval_id: str) -> Optional[dict]:
        with self._lock:
            rec = self._pending_approvals.pop(approval_id, None)
        if rec is not None:
            self._emit_state()
        return rec

    def prune_expired_approvals(self) -> List[str]:
        now = time.time()
        expired: List[str] = []
        with self._lock:
            for aid, rec in list(self._pending_approvals.items()):
                if now > rec.get("expires_at_epoch", 0):
                    self._pending_approvals.pop(aid, None)
                    expired.append(aid)
        if expired:
            self._emit_state()
        return expired

    def list_pending_approvals(self) -> List[dict]:
        self.prune_expired_approvals()
        with self._lock:
            return list(self._pending_approvals.values())

    # ------------------------------------------------------------------
    # Audit Log
    # ------------------------------------------------------------------
    @staticmethod
    def _summarize_target(action_dict: dict) -> str:
        act = str(action_dict.get("action", ""))
        if act in {"mouse_click", "mouse_move"}:
            return f"({action_dict.get('norm_x')}, {action_dict.get('norm_y')})"
        if act == "mouse_scroll":
            return f"clicks={action_dict.get('clicks')}"
        if act == "keyboard_type":
            txt = str(action_dict.get("text", ""))
            return txt[:40] + ("..." if len(txt) > 40 else "")
        if act == "keyboard_hotkey":
            return str(action_dict.get("hotkey", ""))
        if act == "browser_action":
            return f"{action_dict.get('sub_action')} id={action_dict.get('element_id', '-')}"
        return act

    def log_event(
        self,
        source: str,
        action: str,
        target: str,
        decision: str,
        reason: str = "",
        window_title: Optional[str] = None,
    ) -> dict:
        entry = {
            "timestamp": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "source": source,
            "action": action,
            "target": target,
            "window_title": window_title if window_title is not None else self.get_foreground_window_title(),
            "decision": decision,
            "reason": reason,
        }
        with self._lock:
            self._recent_logs.append(entry)
            try:
                self.audit_log_path.parent.mkdir(parents=True, exist_ok=True)
                with self.audit_log_path.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(entry, ensure_ascii=False) + "\n")
            except Exception:
                pass

        for cb in list(self._log_callbacks):
            try:
                cb(entry)
            except Exception:
                pass
        return entry

    def get_recent_logs(self, limit: int = 50) -> List[dict]:
        with self._lock:
            items = list(self._recent_logs)
        return items[-limit:]

    def get_state(self) -> dict:
        self.prune_expired_approvals()
        with self._lock:
            return {
                "armed": self.armed,
                "safety_mode": self.safety_mode,
                "vision_preset": self.vision_preset,
                "ai_guidelines": self.ai_guidelines,
                "auto_start_on_prompt": self.auto_start_on_prompt,
                "turbo_mode": self.turbo_mode,
                "pinned": self.pinned,
                "view_mode": self.view_mode,
                "last_stop_reason": self._last_stop_reason,
                "min_action_interval_ms": self.min_action_interval_ms,
                "blocked_windows": list(self.blocked_windows),
                "pending_approvals": list(self._pending_approvals.values()),
                "recent_logs": list(self._recent_logs)[-30:],
                "active_window": self.get_foreground_window_title(),
            }
