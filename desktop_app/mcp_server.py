"""Standard MCP (Model Context Protocol) JSON-RPC 2.0 stdio server.

Routes tool calls to the running AI PC & Browser Bridge desktop server
(http://127.0.0.1:8765) so all safety guardrails, kill-switches, and audit
logging remain enforced for every AI client.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional


PROTOCOL_VERSION = "2024-11-05"
BASE_DIR = Path(__file__).resolve().parent
try:
    from desktop_app.paths import get_data_dir
    DEFAULT_CONFIG_PATH = get_data_dir() / "config.json"
except Exception:
    DEFAULT_CONFIG_PATH = BASE_DIR / "config.json"
MCP_CLIENT_ID = f"mcp-{uuid.uuid4().hex[:8]}"
_CLIENT_NAME = "MCP AI Client"


TOOLS: List[dict] = [
    {
        "name": "scan_desktop_ui",
        "description": (
            "Zero-screenshot Windows UI Automation scanner for the active desktop app. "
            "Returns interactive buttons, inputs, tabs, menus, and hyperlinks with exact "
            "normalized 0..1000 (norm_x, norm_y) click coordinates as compact text — "
            "use this BEFORE capture_screen_with_crosshair to save vision tokens."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "max_elements": {"type": "integer", "minimum": 1, "maximum": 120, "default": 60, "description": "Maximum controls to return"},
                "filter_text": {"type": "string", "description": "Optional case-insensitive filter matching control name, role, or ID"},
            },
        },
    },
    {
        "name": "capture_screen_with_crosshair",
        "description": (
            "Capture a normalized 0..1000 gridded screenshot of the user's screen with "
            "a red Last-Click Crosshair stamped at the previous action point. Prefer browser_dom_action "
            "inside browsers, scan_desktop_ui on native Windows apps, and region / if_changed "
            "to minimize token usage."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "draw_grid": {"type": "boolean", "description": "Draw 0..1000 ruler ticks", "default": True},
                "max_width": {"type": "integer", "description": "Optional resize width cap in px (defaults to Rules preset)"},
                "jpeg_quality": {"type": "integer", "description": "Optional JPEG quality 35..95 (defaults to Rules preset)"},
                "region": {
                    "type": "array",
                    "items": {"type": "number", "minimum": 0, "maximum": 1000},
                    "minItems": 4,
                    "maxItems": 4,
                    "description": "Optional normalized crop box [x1, y1, x2, y2] in 0..1000 coordinates",
                },
                "if_changed": {"type": "boolean", "default": False, "description": "Skip returning image bytes if the screen barely changed since the last full capture"},
            },
        },
    },
    {
        "name": "mouse_click",
        "description": "Click on screen using normalized 0..1000 coordinates (500,500 = center).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "norm_x": {"type": "number", "minimum": 0, "maximum": 1000},
                "norm_y": {"type": "number", "minimum": 0, "maximum": 1000},
                "button": {"type": "string", "enum": ["left", "right", "middle"], "default": "left"},
                "double": {"type": "boolean", "default": False},
                "reason": {"type": "string", "description": "Why this click is needed"},
            },
            "required": ["norm_x", "norm_y"],
        },
    },
    {
        "name": "mouse_move",
        "description": "Smoothly move the cursor to normalized 0..1000 coordinates.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "norm_x": {"type": "number", "minimum": 0, "maximum": 1000},
                "norm_y": {"type": "number", "minimum": 0, "maximum": 1000},
                "reason": {"type": "string"},
            },
            "required": ["norm_x", "norm_y"],
        },
    },
    {
        "name": "mouse_scroll",
        "description": "Scroll vertically (positive = up, negative = down).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "clicks": {"type": "integer", "default": -3},
                "norm_x": {"type": "number", "minimum": 0, "maximum": 1000},
                "norm_y": {"type": "number", "minimum": 0, "maximum": 1000},
            },
            "required": ["clicks"],
        },
    },
    {
        "name": "keyboard_type",
        "description": "Type literal Unicode text into the focused field. Dangerous shell commands require user approval.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {"type": "string"},
                "reason": {"type": "string"},
            },
            "required": ["text"],
        },
    },
    {
        "name": "keyboard_hotkey",
        "description": "Press a keyboard shortcut such as 'ctrl+c', 'ctrl+v', 'enter', or 'tab'. F12 is reserved for emergency stop.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "hotkey": {"type": "string"},
                "reason": {"type": "string"},
            },
            "required": ["hotkey"],
        },
    },
    {
        "name": "browser_dom_action",
        "description": "Control the connected Chrome/Edge browser tab via safe pre-bundled DOM actions and Set-of-Mark element IDs.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "sub_action": {
                    "type": "string",
                    "enum": ["scan_elements", "click_by_id", "type_by_id", "scroll_page", "list_tabs", "open_tab", "switch_tab", "clear_badges", "clear_cursors"],
                },
                "element_id": {"type": "integer"},
                "text": {"type": "string"},
                "direction": {"type": "string", "enum": ["up", "down"], "default": "down"},
                "url": {"type": "string"},
                "tab_id": {"type": "integer", "description": "Optional target browser tab ID for parallel multi-tab control"},
                "background": {"type": "boolean", "description": "Open new tabs in background without stealing focus", "default": False},
                "worker_id": {"type": "string", "description": "Optional parallel worker ID for colored virtual AI cursor"},
                "worker_label": {"type": "string", "description": "Optional display tag shown beside the virtual AI cursor"},
            },
            "required": ["sub_action"],
        },
    },
    {
        "name": "batch_actions",
        "description": (
            "Run up to 6 safe sequential actions (click, type, hotkey, scroll, browser_action) "
            "in ONE turn to cut latency and AI token costs. Every step still passes safety checks."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "steps": {
                    "type": "array",
                    "maxItems": 6,
                    "items": {"type": "object"},
                    "description": "List of action dicts (e.g. [{'action':'mouse_click','norm_x':500,'norm_y':500}, {'action':'keyboard_type','text':'hi'}])",
                }
            },
            "required": ["steps"],
        },
    },
    {
        "name": "emergency_stop",
        "description": "Immediately disarm the PC controller and cancel all pending actions.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "reason": {"type": "string", "default": "MCP Emergency Stop"},
            },
        },
    },
]


def _load_token() -> str:
    env_tok = os.environ.get("AIPC_BRIDGE_TOKEN")
    if env_tok:
        return env_tok.strip()
    if DEFAULT_CONFIG_PATH.exists():
        try:
            cfg = json.loads(DEFAULT_CONFIG_PATH.read_text(encoding="utf-8"))
            return str(cfg.get("token", ""))
        except Exception:
            pass
    return ""


def _bridge_url() -> str:
    env_url = os.environ.get("AIPC_BRIDGE_URL")
    if env_url:
        return env_url.rstrip("/")
    port = os.environ.get("AIPC_BRIDGE_PORT", "8765")
    return f"http://127.0.0.1:{port}"


def _post_action(payload: dict) -> dict:
    url = f"{_bridge_url()}/api/action"
    token = _load_token()
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "X-Auth-Token": token,
            "X-Client-Id": MCP_CLIENT_ID,
            "X-Client-Name": _CLIENT_NAME,
            "X-Client-Pid": str(os.getpid()),
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=65) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        return {"ok": False, "error": f"HTTP {exc.code}: {raw}"}
    except Exception as exc:
        return {"ok": False, "error": f"Could not reach desktop bridge at {_bridge_url()}: {exc}"}


def _handle_tool_call(name: str, args: dict) -> dict:
    if name == "scan_desktop_ui":
        payload = {
            "action": "scan_desktop_ui",
            "source": "mcp",
            "max_elements": int(args.get("max_elements") or 60),
            "filter_text": str(args.get("filter_text") or ""),
        }
        res = _post_action(payload)
        return {
            "isError": not bool(res.get("ok")),
            "content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False)}],
        }

    if name == "capture_screen_with_crosshair":
        payload = {
            "action": "capture_screen",
            "source": "mcp",
            "draw_grid": bool(args.get("draw_grid", True)),
            "if_changed": bool(args.get("if_changed", False)),
        }
        if args.get("max_width") is not None:
            payload["max_width"] = int(args["max_width"])
        if args.get("jpeg_quality") is not None:
            payload["jpeg_quality"] = int(args["jpeg_quality"])
        if isinstance(args.get("region"), list) and len(args["region"]) == 4:
            payload["region"] = args["region"]
        res = _post_action(payload)
        if not res.get("ok"):
            return {
                "isError": True,
                "content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False)}],
            }
        meta = {
            "screen_size": res.get("screen_size"),
            "image_size": res.get("image_size"),
            "cursor_norm": res.get("cursor_norm"),
            "last_action_point": res.get("last_action_point"),
            "window_title": res.get("window_title"),
        }
        if res.get("region") is not None:
            meta["region"] = res["region"]
        if res.get("screen_changed_pct") is not None:
            meta["screen_changed_pct"] = res["screen_changed_pct"]
        if res.get("unchanged"):
            meta["unchanged"] = True
            return {
                "content": [{"type": "text", "text": json.dumps(meta, ensure_ascii=False)}]
            }
        return {
            "content": [
                {"type": "text", "text": json.dumps(meta, ensure_ascii=False)},
                {
                    "type": "image",
                    "data": res["image_b64"],
                    "mimeType": res.get("mime_type", "image/jpeg"),
                },
            ]
        }

    if name in {"mouse_click", "mouse_move", "mouse_scroll", "keyboard_type", "keyboard_hotkey", "batch_actions", "emergency_stop"}:
        payload = dict(args)
        payload["action"] = name
        payload["source"] = "mcp"
        payload.setdefault("wait_for_approval", True)
        res = _post_action(payload)
        return {
            "isError": not bool(res.get("ok")),
            "content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False)}],
        }

    if name == "browser_dom_action":
        payload = dict(args)
        payload["action"] = "browser_action"
        payload["source"] = "mcp"
        payload.setdefault("wait_for_approval", True)
        res = _post_action(payload)
        return {
            "isError": not bool(res.get("ok")),
            "content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False)}],
        }

    return {
        "isError": True,
        "content": [{"type": "text", "text": f"Unknown tool: {name}"}],
    }


def _send(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _register_client_async(name: str) -> None:
    def _worker() -> None:
        url = f"{_bridge_url()}/api/client/register"
        token = _load_token()
        if not token:
            return
        data = json.dumps(
            {
                "client_id": MCP_CLIENT_ID,
                "name": name,
                "kind": "ai",
                "detail": "MCP",
                "pid": os.getpid(),
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=data,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "X-Auth-Token": token,
                "X-Client-Id": MCP_CLIENT_ID,
                "X-Client-Name": name,
                "X-Client-Pid": str(os.getpid()),
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=1.5):
                pass
        except Exception:
            pass

    threading.Thread(target=_worker, name="McpRegister", daemon=True).start()


def _unregister_client_sync() -> None:
    url = f"{_bridge_url()}/api/client/unregister"
    token = _load_token()
    if not token:
        return
    data = json.dumps({"client_id": MCP_CLIENT_ID}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "X-Auth-Token": token,
            "X-Client-Id": MCP_CLIENT_ID,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=0.8):
            pass
    except Exception:
        pass


def main() -> int:
    global _CLIENT_NAME
    try:
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except Exception as exc:
                sys.stderr.write(f"[mcp] invalid json: {exc}\n")
                continue

            msg_id = msg.get("id")
            method = msg.get("method", "")
            params = msg.get("params") or {}

            # Notifications do not receive responses
            if msg_id is None:
                continue

            if method == "initialize":
                client_info = params.get("clientInfo") or {}
                cname = str(client_info.get("name", "")).strip()
                if cname:
                    _CLIENT_NAME = f"{cname[:22]} (MCP)"
                _register_client_async(_CLIENT_NAME)
                _send(
                    {
                        "jsonrpc": "2.0",
                        "id": msg_id,
                        "result": {
                            "protocolVersion": PROTOCOL_VERSION,
                            "capabilities": {"tools": {}},
                            "serverInfo": {"name": "vidapilot", "version": "1.0.0"},
                        },
                    }
                )
            elif method == "ping":
                _send({"jsonrpc": "2.0", "id": msg_id, "result": {}})
            elif method == "tools/list":
                _send({"jsonrpc": "2.0", "id": msg_id, "result": {"tools": TOOLS}})
            elif method == "tools/call":
                name = str(params.get("name", ""))
                args = params.get("arguments") or {}
                res = _handle_tool_call(name, args)
                _send({"jsonrpc": "2.0", "id": msg_id, "result": res})
            else:
                _send(
                    {
                        "jsonrpc": "2.0",
                        "id": msg_id,
                        "error": {"code": -32601, "message": f"Method not found: {method}"},
                    }
                )
        return 0
    finally:
        _unregister_client_sync()


if __name__ == "__main__":
    raise SystemExit(main())
