"""Local loopback REST + WebSocket bridge server for AI PC & Browser Bridge.

Strictly binds to 127.0.0.1, rejects cross-origin http/https website requests,
and requires X-Auth-Token (or ?token= for /ws) on all privileged routes.
"""

from __future__ import annotations

import asyncio
import ctypes
from ctypes import wintypes
import json
import sys
import threading
import time
import uuid
from datetime import datetime
from typing import Any, Callable, Dict, Optional, Set

from aiohttp import WSMsgType, web

from .controller import PCController
from .licensing import LicenseManager
from .safety import INPUT_ACTIONS, VISION_PRESETS, SafetyManager
from .ui_scanner import scan_foreground_window


AI_CLIENT_IDLE_TTL_S = 90.0


def _is_pid_alive(pid: int) -> bool:
    """Return False when a recorded Windows process ID has definitely exited."""
    if pid <= 0:
        return False
    if sys.platform != "win32":
        return True
    try:
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            # Error 5 (ACCESS_DENIED) means the process exists; error 87 means it does not
            err = ctypes.windll.kernel32.GetLastError()
            return err == 5
        try:
            code = wintypes.DWORD(0)
            ok = ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
            if not ok:
                return True
            return int(code.value) == STILL_ACTIVE
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    except Exception:
        return True


def _origin_allowed(origin: Optional[str]) -> bool:
    """Allow local clients without Origin and browser extensions only."""
    if not origin:
        return True
    low = origin.lower()
    if (
        low.startswith("chrome-extension://")
        or low.startswith("moz-extension://")
        or low.startswith("comet-extension://")
        or low.startswith("edge-extension://")
    ):
        return True
    if low.startswith("http://") or low.startswith("https://"):
        return False
    return False


class BridgeServer:
    """Authenticated local server bridging Desktop Controller, Extension, and MCP."""

    def __init__(
        self,
        safety: SafetyManager,
        controller: PCController,
        host: str = "127.0.0.1",
        port: int = 8765,
        on_extension_status: Optional[Callable[[bool], None]] = None,
        on_preview_updated: Optional[Callable[[], None]] = None,
        on_clients_changed: Optional[Callable[[list[dict]], None]] = None,
        on_arm_requested: Optional[Callable[[str, str], None]] = None,
        on_license_changed: Optional[Callable[[dict], None]] = None,
        license_mgr: Optional[LicenseManager] = None,
    ) -> None:
        self.safety = safety
        self.controller = controller
        self.host = host
        self.port = port
        self._on_extension_status = on_extension_status
        self._on_preview_updated = on_preview_updated
        self._on_clients_changed = on_clients_changed
        self._on_arm_requested = on_arm_requested
        self._on_license_changed = on_license_changed
        self.license_mgr = license_mgr or LicenseManager(base_dir=safety.base_dir)

        self._clients_lock = threading.RLock()
        self._ws_clients: Set[web.WebSocketResponse] = set()
        self._ws_by_id: Dict[str, web.WebSocketResponse] = {}
        self._ws_meta: Dict[str, dict] = {}
        self._ai_clients: Dict[str, dict] = {}
        self._revoked_client_ids: Set[str] = set()
        self._approval_futures: Dict[str, asyncio.Future[bool]] = {}
        self._browser_rpc_futures: Dict[str, asyncio.Future[dict]] = {}
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._runner: Optional[web.AppRunner] = None
        self._site: Optional[web.TCPSite] = None

        self.app = web.Application(
            middlewares=[self._security_middleware],
            client_max_size=16 * 1024 * 1024,
        )
        self.app.router.add_get("/health", self.handle_health)
        self.app.router.add_get("/api/state", self.handle_get_state)
        self.app.router.add_get("/api/clients", self.handle_get_clients)
        self.app.router.add_post("/api/clients/disconnect", self.handle_disconnect_client)
        self.app.router.add_post("/api/client/register", self.handle_register_client)
        self.app.router.add_post("/api/client/unregister", self.handle_unregister_client)
        self.app.router.add_get("/api/license", self.handle_get_license)
        self.app.router.add_post("/api/license/activate", self.handle_activate_license)
        self.app.router.add_post("/api/license/deactivate", self.handle_deactivate_license)
        self.app.router.add_post("/api/arm", self.handle_arm)
        self.app.router.add_post("/api/emergency_stop", self.handle_emergency_stop)
        self.app.router.add_post("/api/approval", self.handle_approval)
        self.app.router.add_post("/api/action", self.handle_action)
        self.app.router.add_get("/api/rules", self.handle_get_rules)
        self.app.router.add_post("/api/settings", self.handle_settings)
        self.app.router.add_get("/ws", self.handle_ws)

        # Forward safety events to connected extension WebSockets
        self.safety.on_state_change(self._schedule_broadcast_state)
        self.safety.on_log(self._schedule_broadcast_log)
        self.safety.on_emergency_stop(self._on_emergency_stop)

    @property
    def extension_connected(self) -> bool:
        with self._clients_lock:
            return len(self._ws_clients) > 0

    @staticmethod
    def _infer_ws_client_info(request: web.Request) -> tuple[str, str]:
        origin = (request.headers.get("Origin") or "").lower()
        ua = (request.headers.get("User-Agent") or "").lower()
        if "comet" in origin or "comet" in ua:
            return ("Comet Extension", "Browser")
        if "edg/" in ua or "edge-extension://" in origin:
            return ("Edge Extension", "Browser")
        if "moz-extension://" in origin or "firefox" in ua:
            return ("Firefox Extension", "Browser")
        if "chrome-extension://" in origin:
            return ("Chrome Extension", "Browser")
        return ("WebSocket Client", "Local WS")

    def _emit_clients_changed(self) -> None:
        if self._on_clients_changed:
            try:
                self._on_clients_changed(self.get_connected_clients())
            except Exception:
                pass

    def _prune_stale_ai_clients_locked(self, now: float) -> bool:
        stale = []
        for cid, meta in self._ai_clients.items():
            if now - float(meta.get("last_seen", now)) > AI_CLIENT_IDLE_TTL_S:
                stale.append(cid)
                continue
            pid = meta.get("pid")
            if isinstance(pid, int) and pid > 0 and not _is_pid_alive(pid):
                stale.append(cid)
        for cid in stale:
            self._ai_clients.pop(cid, None)
        return bool(stale)

    def get_connected_clients(self) -> list[dict]:
        now = time.time()
        pruned = False
        with self._clients_lock:
            pruned = self._prune_stale_ai_clients_locked(now)
            combined = [dict(m) for m in self._ws_meta.values()] + [dict(m) for m in self._ai_clients.values()]
        if pruned:
            self._emit_clients_changed()
        combined.sort(key=lambda c: (0 if c.get("kind") == "extension" else 1, c.get("connected_at", ""), c.get("id", "")))
        return combined

    def _can_accept_ai_worker(self, client_id: str) -> tuple[bool, str]:
        now = time.time()
        pruned = False
        allowed = False
        with self._clients_lock:
            pruned = self._prune_stale_ai_clients_locked(now)
            if client_id in self._ai_clients or len(self._ai_clients) < self.license_mgr.max_ai_workers:
                allowed = True
        if pruned:
            self._emit_clients_changed()
        if allowed:
            return (True, "")
        return (
            False,
            "Free includes full OS control for 1 active AI worker. Activate VidaPilot Pro ($10 one-time) in the Plans tab to run up to 5 parallel AI workers & multi-tab virtual cursors.",
        )

    def _upsert_ai_client(
        self,
        client_id: str,
        name: str,
        detail: str = "MCP / API",
        pid: Optional[int] = None,
    ) -> None:
        now = time.time()
        changed = False
        valid_pid = pid if (isinstance(pid, int) and pid > 0) else None
        with self._clients_lock:
            existing = self._ai_clients.get(client_id)
            if existing is None:
                entry = {
                    "id": client_id,
                    "name": name[:32],
                    "kind": "ai",
                    "detail": detail[:24],
                    "connected_at": datetime.now().strftime("%H:%M:%S"),
                    "last_seen": now,
                }
                if valid_pid is not None:
                    entry["pid"] = valid_pid
                self._ai_clients[client_id] = entry
                changed = True
            else:
                if existing.get("name") != name[:32] or existing.get("detail") != detail[:24]:
                    existing["name"] = name[:32]
                    existing["detail"] = detail[:24]
                    changed = True
                if valid_pid is not None and existing.get("pid") != valid_pid:
                    existing["pid"] = valid_pid
                existing["last_seen"] = now
        if changed:
            self._emit_clients_changed()

    def disconnect_client(self, client_id: str) -> bool:
        """Thread-safe kick/revocation for either a WebSocket extension or an AI/MCP client."""
        ws_to_close: Optional[web.WebSocketResponse] = None
        meta_name = client_id
        kind = ""
        with self._clients_lock:
            if client_id in self._ws_by_id:
                ws_to_close = self._ws_by_id.pop(client_id)
                meta = self._ws_meta.pop(client_id, {})
                meta_name = str(meta.get("name", client_id))
                self._ws_clients.discard(ws_to_close)
                kind = "extension"
            elif client_id in self._ai_clients:
                meta = self._ai_clients.pop(client_id, {})
                meta_name = str(meta.get("name", client_id))
                self._revoked_client_ids.add(client_id)
                kind = "ai"
            else:
                return False

        if kind == "extension" and ws_to_close is not None:
            if self._loop and not self._loop.is_closed():
                async def _kick_ws(target_ws: web.WebSocketResponse) -> None:
                    try:
                        await target_ws.send_str(
                            json.dumps({"type": "kicked", "reason": "Disconnected from VidaPilot Desktop"})
                        )
                    except Exception:
                        pass
                    try:
                        await target_ws.close(code=4001, message=b"Disconnected by user")
                    except Exception:
                        pass
                self._loop.call_soon_threadsafe(lambda: asyncio.create_task(_kick_ws(ws_to_close)))
            self.safety.log_event("gui", "client_disconnect", meta_name, "ok", f"Disconnected {client_id}")
            if self._on_extension_status:
                self._on_extension_status(self.extension_connected)
            self._emit_clients_changed()
            return True

        self.safety.log_event("gui", "client_disconnect", meta_name, "ok", f"Revoked {client_id}")
        self._emit_clients_changed()
        return True

    def disconnect_all_clients(self) -> int:
        ids = [str(c.get("id", "")) for c in self.get_connected_clients() if c.get("id")]
        count = 0
        for cid in ids:
            if self.disconnect_client(cid):
                count += 1
        return count

    def clear_all_browser_cursors(self) -> bool:
        if not self._loop or self._loop.is_closed() or not self._ws_clients:
            return False
        self._loop.call_soon_threadsafe(
            lambda: asyncio.create_task(
                self._relay_browser_action({"action": "browser_action", "sub_action": "clear_cursors"})
            )
        )
        self.safety.log_event("gui", "clear_cursors", "browser", "ok", "Cleared virtual AI cursors")
        return True

    def _extract_token(self, request: web.Request) -> Optional[str]:
        tok = request.headers.get("X-Auth-Token")
        if tok:
            return tok.strip()
        auth = request.headers.get("Authorization", "")
        if auth.lower().startswith("bearer "):
            return auth[7:].strip()
        if request.path == "/ws":
            return request.query.get("token")
        return None

    @web.middleware
    async def _security_middleware(self, request: web.Request, handler):
        origin = request.headers.get("Origin")
        if not _origin_allowed(origin):
            return web.json_response(
                {"ok": False, "error": "Forbidden Origin: websites cannot access the local PC bridge."},
                status=403,
            )

        # Allow CORS preflight only for extension origins
        if request.method == "OPTIONS":
            resp = web.Response(status=204)
            if origin:
                resp.headers["Access-Control-Allow-Origin"] = origin
                resp.headers["Access-Control-Allow-Headers"] = "Content-Type, X-Auth-Token, Authorization"
                resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
            return resp

        # /health is intentionally unauthenticated for discovery/readiness checks
        if request.path != "/health":
            token = self._extract_token(request)
            if not self.safety.verify_token(token):
                return web.json_response(
                    {"ok": False, "error": "Unauthorized: invalid or missing pairing token."},
                    status=401,
                )

        resp = await handler(request)
        if origin and isinstance(resp, web.StreamResponse) and request.path != "/ws":
            resp.headers["Access-Control-Allow-Origin"] = origin
        return resp

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    async def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._runner = web.AppRunner(self.app)
        await self._runner.setup()
        self._site = web.TCPSite(self._runner, self.host, self.port)
        await self._site.start()

    async def stop(self) -> None:
        for fut in list(self._approval_futures.values()):
            if not fut.done():
                fut.set_result(False)
        self._approval_futures.clear()

        for fut in list(self._browser_rpc_futures.values()):
            if not fut.done():
                fut.set_result({"ok": False, "error": "Server shutting down"})
        self._browser_rpc_futures.clear()

        with self._clients_lock:
            clients_to_close = list(self._ws_clients)
            self._ws_clients.clear()
            self._ws_by_id.clear()
            self._ws_meta.clear()
            self._ai_clients.clear()
        for ws in clients_to_close:
            try:
                await ws.close()
            except Exception:
                pass

        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None

    # ------------------------------------------------------------------
    # Broadcast helpers (thread-safe for GUI / KillSwitch callbacks)
    # ------------------------------------------------------------------
    def _on_emergency_stop(self, reason: str) -> None:
        if self._loop and not self._loop.is_closed():
            def _cancel():
                for aid, fut in list(self._approval_futures.items()):
                    if not fut.done():
                        fut.set_result(False)
                self._approval_futures.clear()
                asyncio.create_task(
                    self._broadcast({"type": "emergency_stop", "reason": reason, "state": self.safety.get_state()})
                )
            self._loop.call_soon_threadsafe(_cancel)

    def _schedule_broadcast_state(self, state: dict) -> None:
        if self._loop and not self._loop.is_closed() and self._ws_clients:
            payload = dict(state)
            payload["extension_connected"] = self.extension_connected
            payload["connected_clients"] = self.get_connected_clients()
            payload["license"] = self.license_mgr.get_status()
            self._loop.call_soon_threadsafe(
                lambda: asyncio.create_task(self._broadcast({"type": "state", "state": payload}))
            )

    def _schedule_broadcast_log(self, entry: dict) -> None:
        if self._loop and not self._loop.is_closed() and self._ws_clients:
            self._loop.call_soon_threadsafe(
                lambda: asyncio.create_task(self._broadcast({"type": "log", "entry": entry}))
            )

    async def _broadcast(self, message: dict) -> None:
        if not self._ws_clients:
            return
        raw = json.dumps(message, ensure_ascii=False)
        dead: list[web.WebSocketResponse] = []
        for ws in list(self._ws_clients):
            try:
                await ws.send_str(raw)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self._ws_clients.discard(ws)

    def resolve_approval(self, approval_id: str, approve: bool, source: str = "gui") -> bool:
        """Thread-safe approval resolution callable from either GUI or HTTP route."""
        rec = self.safety.pop_pending_approval(approval_id)
        decision_str = "approved" if approve else "denied"
        if rec:
            self.safety.log_event(
                source,
                rec.get("action", "approval"),
                self.safety._summarize_target(rec.get("details", {})),
                decision_str,
                f"User {decision_str} pending action {approval_id}",
                window_title=rec.get("window_title", ""),
            )

        if self._loop and not self._loop.is_closed():
            def _resolve():
                fut = self._approval_futures.pop(approval_id, None)
                if fut and not fut.done():
                    fut.set_result(bool(approve))
            self._loop.call_soon_threadsafe(_resolve)
        return rec is not None

    # ------------------------------------------------------------------
    # HTTP Handlers
    # ------------------------------------------------------------------
    async def handle_health(self, request: web.Request) -> web.Response:
        return web.json_response(
            {
                "ok": True,
                "app": "vidapilot",
                "version": "1.0.0",
                "armed": self.safety.armed,
                "safety_mode": self.safety.safety_mode,
                "extension_connected": self.extension_connected,
                "connected_clients_count": len(self.get_connected_clients()),
                "tier": self.license_mgr.tier,
                "max_ai_workers": self.license_mgr.max_ai_workers,
            }
        )

    async def handle_get_license(self, request: web.Request) -> web.Response:
        return web.json_response({"ok": True, "license": self.license_mgr.get_status()})

    async def handle_activate_license(self, request: web.Request) -> web.Response:
        try:
            body = await request.json()
        except Exception:
            return web.json_response({"ok": False, "error": "Invalid JSON body"}, status=400)
        key = str(body.get("license_key", "")).strip()
        provider = body.get("provider")
        res = await asyncio.to_thread(self.license_mgr.activate, key, provider)
        if res.get("ok"):
            lic = self.license_mgr.get_status()
            plan = str(lic.get("plan") or "pro")
            label = "VidaPilot Studio activated" if plan == "team" else "VidaPilot Pro activated"
            self.safety.log_event("gui", "license_activate", plan, "ok", label)
            self._schedule_broadcast_state(self.safety.get_state())
            if self._on_license_changed:
                try:
                    self._on_license_changed(lic)
                except Exception:
                    pass
        return web.json_response(res, status=200 if res.get("ok") else 400)

    async def handle_deactivate_license(self, request: web.Request) -> web.Response:
        res = await asyncio.to_thread(self.license_mgr.deactivate)
        lic = self.license_mgr.get_status()
        self.safety.log_event("gui", "license_deactivate", "free", "ok", "Switched back to Free")
        self._schedule_broadcast_state(self.safety.get_state())
        if self._on_license_changed:
            try:
                self._on_license_changed(lic)
            except Exception:
                pass
        return web.json_response(res)

    async def handle_get_clients(self, request: web.Request) -> web.Response:
        return web.json_response({"ok": True, "clients": self.get_connected_clients()})

    async def handle_disconnect_client(self, request: web.Request) -> web.Response:
        try:
            body = await request.json()
        except Exception:
            return web.json_response({"ok": False, "error": "Invalid JSON body"}, status=400)
        client_id = str(body.get("client_id", "")).strip()
        if not client_id:
            return web.json_response({"ok": False, "error": "Missing client_id"}, status=400)
        ok = self.disconnect_client(client_id)
        return web.json_response({"ok": ok, "client_id": client_id, "clients": self.get_connected_clients()})

    async def handle_register_client(self, request: web.Request) -> web.Response:
        try:
            body = await request.json()
        except Exception:
            return web.json_response({"ok": False, "error": "Invalid JSON body"}, status=400)
        client_id = str(body.get("client_id", "")).strip()
        if not client_id:
            return web.json_response({"ok": False, "error": "Missing client_id"}, status=400)
        with self._clients_lock:
            if client_id in self._revoked_client_ids:
                return web.json_response(
                    {"ok": False, "status": "disconnected", "error": "Disconnected by user in VidaPilot Desktop."},
                    status=403,
                )
        allowed, limit_msg = self._can_accept_ai_worker(client_id)
        if not allowed:
            return web.json_response(
                {"ok": False, "status": "pro_required", "error": limit_msg},
                status=402,
            )
        name = str(body.get("name", "MCP AI Client")).strip() or "MCP AI Client"
        detail = str(body.get("detail", "MCP")).strip() or "MCP"
        raw_pid = body.get("pid") or request.headers.get("X-Client-Pid")
        try:
            pid = int(raw_pid) if raw_pid is not None and str(raw_pid).strip() else None
        except Exception:
            pid = None
        self._upsert_ai_client(client_id, name, detail=detail, pid=pid)
        return web.json_response({"ok": True, "client_id": client_id, "clients": self.get_connected_clients()})

    async def handle_unregister_client(self, request: web.Request) -> web.Response:
        """Allow an MCP/API worker to release its slot cleanly on shutdown (without revocation)."""
        try:
            body = await request.json()
        except Exception:
            body = {}
        client_id = (str(body.get("client_id", "")).strip() or (request.headers.get("X-Client-Id") or "").strip())
        if not client_id:
            return web.json_response({"ok": False, "error": "Missing client_id"}, status=400)
        removed = False
        with self._clients_lock:
            if client_id in self._ai_clients:
                self._ai_clients.pop(client_id, None)
                removed = True
        if removed:
            self.safety.log_event("ai", "client_unregister", client_id, "ok", "Released worker slot cleanly")
            self._emit_clients_changed()
        return web.json_response({"ok": True, "removed": removed, "client_id": client_id})

    async def handle_get_state(self, request: web.Request) -> web.Response:
        include_image = request.query.get("include_image", "0") == "1"
        state = self.safety.get_state()
        state["extension_connected"] = self.extension_connected
        state["connected_clients"] = self.get_connected_clients()
        state["license"] = self.license_mgr.get_status()
        state["last_action_point"] = self.controller.last_action_point
        if include_image and self.controller.last_screenshot_data_url:
            state["last_screenshot_data_url"] = self.controller.last_screenshot_data_url
        return web.json_response({"ok": True, "state": state})

    async def handle_arm(self, request: web.Request) -> web.Response:
        try:
            body = await request.json()
        except Exception:
            return web.json_response({"ok": False, "error": "Invalid JSON body"}, status=400)

        source = str(body.get("source", "api"))
        if "safety_mode" in body and body["safety_mode"]:
            try:
                self.safety.set_safety_mode(str(body["safety_mode"]), source=source)
            except ValueError as exc:
                return web.json_response({"ok": False, "error": str(exc)}, status=400)

        if "armed" in body:
            self.safety.set_armed(bool(body["armed"]), source=source)

        state = self.safety.get_state()
        state["extension_connected"] = self.extension_connected
        return web.json_response({"ok": True, "state": state})

    async def handle_get_rules(self, request: web.Request) -> web.Response:
        return web.json_response(
            {
                "ok": True,
                "vision_preset": self.safety.vision_preset,
                "ai_guidelines": self.safety.ai_guidelines,
                "auto_start_on_prompt": self.safety.auto_start_on_prompt,
                "blocked_windows": list(self.safety.blocked_windows),
            }
        )

    async def handle_settings(self, request: web.Request) -> web.Response:
        try:
            body = await request.json()
        except Exception:
            return web.json_response({"ok": False, "error": "Invalid JSON body"}, status=400)

        source = str(body.get("source", "api"))
        if "safety_mode" in body:
            try:
                self.safety.set_safety_mode(str(body["safety_mode"]), source=source)
            except ValueError as exc:
                return web.json_response({"ok": False, "error": str(exc)}, status=400)
        if "vision_preset" in body:
            try:
                self.safety.set_vision_preset(str(body["vision_preset"]), source=source)
            except ValueError as exc:
                return web.json_response({"ok": False, "error": str(exc)}, status=400)
        if "ai_guidelines" in body:
            self.safety.set_ai_guidelines(str(body["ai_guidelines"]), source=source)
        if "auto_start_on_prompt" in body:
            self.safety.set_auto_start_on_prompt(bool(body["auto_start_on_prompt"]), source=source)
        if "turbo_mode" in body:
            if not self.license_mgr.active:
                return web.json_response(
                    {
                        "ok": False,
                        "status": "pro_required",
                        "error": "Turbo 80ms speed requires VidaPilot Pro or Studio. Activate your key in the Plans tab.",
                    },
                    status=402,
                )
            self.safety.set_turbo_mode(bool(body["turbo_mode"]), source=source)
        if "blocked_windows" in body and isinstance(body["blocked_windows"], list):
            self.safety.set_blocked_windows(body["blocked_windows"], source=source)

        return web.json_response({"ok": True, "state": self.safety.get_state()})

    async def handle_emergency_stop(self, request: web.Request) -> web.Response:
        reason = "API Emergency Stop"
        try:
            body = await request.json()
            if isinstance(body, dict) and body.get("reason"):
                reason = str(body["reason"])
        except Exception:
            pass
        res = self.safety.emergency_stop(reason)
        return web.json_response(res)

    async def handle_approval(self, request: web.Request) -> web.Response:
        try:
            body = await request.json()
        except Exception:
            return web.json_response({"ok": False, "error": "Invalid JSON body"}, status=400)

        approval_id = str(body.get("approval_id", "")).strip()
        approve = bool(body.get("approve", False))
        source = str(body.get("source", "extension"))
        if not approval_id:
            return web.json_response({"ok": False, "error": "Missing approval_id"}, status=400)

        found = self.resolve_approval(approval_id, approve, source=source)
        if not approve and body.get("disarm", False):
            self.safety.emergency_stop("User denied action and disarmed")

        return web.json_response({"ok": found, "approval_id": approval_id, "approved": approve})

    async def handle_action(self, request: web.Request) -> web.Response:
        try:
            body = await request.json()
        except Exception:
            return web.json_response({"ok": False, "error": "Invalid JSON body"}, status=400)

        if not isinstance(body, dict) or not body.get("action"):
            return web.json_response({"ok": False, "error": "Missing 'action' field"}, status=400)

        source = str(body.get("source", "ai"))
        client_id = (request.headers.get("X-Client-Id") or str(body.get("client_id", ""))).strip()
        if client_id:
            with self._clients_lock:
                if client_id in self._revoked_client_ids:
                    return web.json_response(
                        {"ok": False, "status": "disconnected", "error": "Disconnected by user in VidaPilot Desktop."},
                        status=403,
                    )

        eff_id = ""
        eff_name = ""
        if source != "gui":
            eff_id = client_id or f"api-{source}"
            allowed, limit_msg = self._can_accept_ai_worker(eff_id)
            if not allowed:
                return web.json_response(
                    {"ok": False, "status": "pro_required", "error": limit_msg},
                    status=402,
                )
            hdr_name = (request.headers.get("X-Client-Name") or "").strip()
            if hdr_name:
                eff_name = hdr_name
                eff_detail = "MCP" if source == "mcp" else "API"
            elif source == "mcp":
                eff_name = "MCP AI Client"
                eff_detail = "MCP"
            else:
                eff_name = "Local API Client"
                eff_detail = "HTTP"
            raw_pid = request.headers.get("X-Client-Pid") or body.get("pid")
            try:
                pid = int(raw_pid) if raw_pid is not None and str(raw_pid).strip() else None
            except Exception:
                pid = None
            self._upsert_ai_client(eff_id, eff_name, detail=eff_detail, pid=pid)

        if eff_id and not body.get("worker_id"):
            body["worker_id"] = eff_id
        if eff_name and not body.get("worker_label"):
            body["worker_label"] = eff_name

        act_name = str(body.get("action", "")).lower().strip()
        if not self.safety.armed and source != "gui" and act_name not in {"ping", "status", "emergency_stop"}:
            if self.safety.auto_start_on_prompt:
                self.safety.set_armed(True, source="auto_start")
            elif self._on_arm_requested:
                try:
                    self._on_arm_requested(eff_name or source, act_name)
                except Exception:
                    pass

        result = await self.execute_action(body, source=source)
        return web.json_response(result)

    # ------------------------------------------------------------------
    # Unified Action Execution Pipeline
    # ------------------------------------------------------------------
    async def execute_action(self, action_dict: dict, source: str = "ai") -> dict:
        action = str(action_dict.get("action", "")).lower().strip()
        wait_for_approval = bool(action_dict.get("wait_for_approval", False))
        dry_run = bool(action_dict.get("dry_run", False))

        if action == "emergency_stop":
            return self.safety.emergency_stop(str(action_dict.get("reason", "AI/User Emergency Stop")))

        if action in {"ping", "status"}:
            st = self.safety.get_state()
            st["extension_connected"] = self.extension_connected
            return {"ok": True, "status": "ok", "state": st}

        # Auto-pace fast consecutive physical input actions instead of hard-failing them
        if action in INPUT_ACTIONS and self.safety.armed and not dry_run:
            wait_ms = self.safety.get_input_cooldown_ms()
            if wait_ms > 0:
                await asyncio.sleep((wait_ms + 5) / 1000.0)

        verdict = self.safety.evaluate_action(action_dict, source=source)
        decision = verdict["decision"]
        reason = verdict["reason"]
        window_title = verdict["window_title"]
        target = self.safety._summarize_target(action_dict)

        if decision == "block":
            self.safety.log_event(source, action, target, "blocked", reason, window_title=window_title)
            return {
                "ok": False,
                "status": "blocked",
                "action": action,
                "reason": reason,
                "window_title": window_title,
            }

        if decision == "confirm":
            rec = self.safety.create_pending_approval(action_dict, reason, window_title, source=source)
            approval_id = rec["approval_id"]
            loop = asyncio.get_running_loop()
            fut: asyncio.Future[bool] = loop.create_future()
            self._approval_futures[approval_id] = fut

            await self._broadcast({"type": "approval_request", "approval": rec})

            if not wait_for_approval:
                return {
                    "ok": False,
                    "status": "pending_approval",
                    "approval_id": approval_id,
                    "action": action,
                    "reason": reason,
                    "window_title": window_title,
                    "message": "Action paused awaiting human approval in Safety HUD or Extension Side Panel.",
                }

            try:
                approved = await asyncio.wait_for(fut, timeout=60.0)
            except asyncio.TimeoutError:
                self._approval_futures.pop(approval_id, None)
                self.safety.pop_pending_approval(approval_id)
                self.safety.log_event(source, action, target, "expired", "Approval timed out", window_title=window_title)
                return {
                    "ok": False,
                    "status": "denied_timeout",
                    "approval_id": approval_id,
                    "reason": "Human approval timed out after 60s.",
                }

            if not approved:
                return {
                    "ok": False,
                    "status": "denied_by_user",
                    "approval_id": approval_id,
                    "reason": "User denied this high-risk action.",
                }

        # Execute the permitted/approved action
        return await self._dispatch_action(action, action_dict, source=source, dry_run=dry_run, window_title=window_title)

    async def _dispatch_action(
        self,
        action: str,
        action_dict: dict,
        source: str,
        dry_run: bool,
        window_title: str,
    ) -> dict:
        target = self.safety._summarize_target(action_dict)

        if action == "batch_actions":
            steps = action_dict.get("steps") or []
            if not isinstance(steps, list) or not steps:
                return {"ok": False, "status": "error", "error": "Provide a non-empty 'steps' array (up to 6 actions)."}
            if len(steps) > 6:
                steps = steps[:6]
            before_thumb = None if dry_run else await asyncio.to_thread(self.controller.grab_diff_thumb)
            results: list[dict] = []
            for idx, step in enumerate(steps):
                if not isinstance(step, dict) or not step.get("action"):
                    results.append({"ok": False, "status": "error", "error": f"Step {idx + 1} missing 'action'."})
                    break
                sub_act = str(step.get("action", "")).lower().strip()
                if sub_act == "batch_actions":
                    results.append({"ok": False, "status": "error", "error": "Nested batch_actions is not allowed."})
                    break
                if idx > 0:
                    await asyncio.sleep(max(0.12, self.safety.min_action_interval_ms / 1000.0))
                if not self.safety.armed and sub_act not in {"ping", "status", "emergency_stop", "browser_action"}:
                    results.append({"ok": False, "status": "blocked", "reason": "Controller disarmed mid-batch."})
                    break
                res = await self.execute_action(step, source=source)
                results.append(res)
                if not res.get("ok"):
                    return {
                        "ok": False,
                        "status": res.get("status", "stopped"),
                        "executed_count": idx,
                        "results": results,
                        "stopped_reason": res.get("reason") or res.get("error") or "Step did not succeed",
                    }
            out = {"ok": True, "status": "executed", "executed_count": len(results), "results": results}
            if before_thumb is not None:
                await asyncio.sleep(0.06)
                after_thumb = await asyncio.to_thread(self.controller.grab_diff_thumb)
                after_title = self.safety.get_foreground_window_title()
                out["window_title"] = after_title
                out["window_changed"] = after_title != window_title
                diff_pct = self.controller.compute_diff_pct(before_thumb, after_thumb)
                if diff_pct is not None:
                    out["screen_changed_pct"] = diff_pct
            return out

        if action == "scan_desktop_ui":
            max_elements = int(action_dict.get("max_elements") or 60)
            filter_text = str(action_dict.get("filter_text") or "")
            res = await asyncio.to_thread(
                scan_foreground_window,
                self.controller.get_screen_size(),
                max_elements,
                filter_text,
            )
            self.safety.log_event(
                source,
                action,
                f"{res.get('count', 0)} controls",
                "executed" if res.get("ok") else "failed",
                filter_text or str(res.get("error", "")),
                window_title=window_title,
            )
            res["status"] = "executed" if res.get("ok") else "failed"
            res.setdefault("window_title", window_title)
            return res

        if action == "capture_screen":
            preset = VISION_PRESETS.get(self.safety.vision_preset, VISION_PRESETS["eco"])
            draw_grid = bool(action_dict.get("draw_grid", True))
            max_width = int(action_dict.get("max_width") or preset["max_width"])
            jpeg_quality = int(action_dict.get("jpeg_quality") or preset["jpeg_quality"])
            region = action_dict.get("region")
            if_changed = bool(action_dict.get("if_changed", False))
            res = await asyncio.to_thread(
                self.controller.capture_screen,
                draw_grid,
                max_width,
                jpeg_quality,
                region,
                if_changed,
            )
            if not res.get("unchanged") and self._on_preview_updated:
                try:
                    self._on_preview_updated()
                except Exception:
                    pass
            detail_msg = "Screen unchanged (skipped image)" if res.get("unchanged") else "Captured screenshot"
            self.safety.log_event(source, action, f"{res['screen_size'][0]}x{res['screen_size'][1]}", "executed", detail_msg, window_title=window_title)
            res["status"] = "executed"
            res["window_title"] = window_title
            return res

        async def _finish_input_action(res_dict: dict, before_thumb: Optional[bytes]) -> dict:
            if not dry_run and res_dict.get("ok") and before_thumb is not None:
                await asyncio.sleep(0.06)
                after_thumb = await asyncio.to_thread(self.controller.grab_diff_thumb)
                after_title = self.safety.get_foreground_window_title()
                res_dict["window_title"] = after_title
                res_dict["window_changed"] = after_title != window_title
                diff_pct = self.controller.compute_diff_pct(before_thumb, after_thumb)
                if diff_pct is not None:
                    res_dict["screen_changed_pct"] = diff_pct
            return res_dict

        if action == "mouse_move":
            nx = float(action_dict.get("norm_x", 500))
            ny = float(action_dict.get("norm_y", 500))
            self.safety.mark_input_executed()
            res = await asyncio.to_thread(self.controller.mouse_move, nx, ny, dry_run)
            self.safety.log_event(source, action, f"({int(nx)}, {int(ny)})", "executed" if res.get("ok") else "failed", "dry_run" if dry_run else "", window_title=window_title)
            res["status"] = "executed" if res.get("ok") else "failed"
            return res

        if action == "mouse_click":
            nx = float(action_dict.get("norm_x", 500))
            ny = float(action_dict.get("norm_y", 500))
            btn = str(action_dict.get("button", "left"))
            dbl = bool(action_dict.get("double", False))
            before_thumb = None if dry_run else await asyncio.to_thread(self.controller.grab_diff_thumb)
            self.safety.mark_input_executed()
            res = await asyncio.to_thread(self.controller.mouse_click, nx, ny, btn, dbl, dry_run)
            self.safety.log_event(source, action, f"({int(nx)}, {int(ny)}) {btn}", "executed" if res.get("ok") else "failed", "dry_run" if dry_run else "", window_title=window_title)
            res["status"] = "executed" if res.get("ok") else "failed"
            return await _finish_input_action(res, before_thumb)

        if action == "mouse_scroll":
            clicks = int(action_dict.get("clicks", -3))
            nx = float(action_dict["norm_x"]) if action_dict.get("norm_x") is not None else None
            ny = float(action_dict["norm_y"]) if action_dict.get("norm_y") is not None else None
            before_thumb = None if dry_run else await asyncio.to_thread(self.controller.grab_diff_thumb)
            self.safety.mark_input_executed()
            res = await asyncio.to_thread(self.controller.mouse_scroll, clicks, nx, ny, dry_run)
            self.safety.log_event(source, action, f"clicks={clicks}", "executed" if res.get("ok") else "failed", "dry_run" if dry_run else "", window_title=window_title)
            res["status"] = "executed" if res.get("ok") else "failed"
            return await _finish_input_action(res, before_thumb)

        if action == "keyboard_type":
            text = str(action_dict.get("text", ""))
            before_thumb = None if dry_run else await asyncio.to_thread(self.controller.grab_diff_thumb)
            self.safety.mark_input_executed()
            res = await asyncio.to_thread(self.controller.keyboard_type, text, dry_run)
            self.safety.log_event(source, action, target, "executed" if res.get("ok") else "failed", "dry_run" if dry_run else "", window_title=window_title)
            res["status"] = "executed" if res.get("ok") else "failed"
            return await _finish_input_action(res, before_thumb)

        if action == "keyboard_hotkey":
            hotkey = str(action_dict.get("hotkey", ""))
            before_thumb = None if dry_run else await asyncio.to_thread(self.controller.grab_diff_thumb)
            self.safety.mark_input_executed()
            res = await asyncio.to_thread(self.controller.keyboard_hotkey, hotkey, dry_run)
            self.safety.log_event(source, action, hotkey, "executed" if res.get("ok") else "failed", "dry_run" if dry_run else "", window_title=window_title)
            res["status"] = "executed" if res.get("ok") else "failed"
            return await _finish_input_action(res, before_thumb)

        if action == "browser_action":
            res = await self._relay_browser_action(action_dict)
            self.safety.log_event(
                source,
                action,
                target,
                "executed" if res.get("ok") else "failed",
                res.get("error", ""),
                window_title=window_title,
            )
            res.setdefault("status", "executed" if res.get("ok") else "failed")
            return res

        return {"ok": False, "status": "error", "error": f"Unknown action: {action}"}

    async def _relay_browser_action(self, action_dict: dict) -> dict:
        if not self._ws_clients:
            return {"ok": False, "error": "Chrome/Edge extension is not connected over WebSocket."}

        rpc_id = uuid.uuid4().hex[:12]
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[dict] = loop.create_future()
        self._browser_rpc_futures[rpc_id] = fut

        payload = {
            "type": "browser_rpc",
            "rpc_id": rpc_id,
            "command": {
                "sub_action": action_dict.get("sub_action", "scan_elements"),
                "element_id": action_dict.get("element_id"),
                "text": action_dict.get("text"),
                "direction": action_dict.get("direction", "down"),
                "url": action_dict.get("url"),
                "tab_id": action_dict.get("tab_id"),
                "show_badges": action_dict.get("show_badges", True),
                "confirmed": bool(action_dict.get("confirmed", False)),
                "worker_id": str(action_dict.get("worker_id") or "ai-1"),
                "worker_label": str(action_dict.get("worker_label") or "AI #1"),
                "background": bool(action_dict.get("background", False)),
            },
        }
        ws = next(iter(self._ws_clients))
        try:
            await ws.send_str(json.dumps(payload, ensure_ascii=False))
            return await asyncio.wait_for(fut, timeout=10.0)
        except asyncio.TimeoutError:
            return {"ok": False, "error": "Timed out waiting for browser extension response (10s)."}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        finally:
            self._browser_rpc_futures.pop(rpc_id, None)

    # ------------------------------------------------------------------
    # WebSocket Handler for Chrome / Edge Extension
    # ------------------------------------------------------------------
    async def handle_ws(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=20.0)
        await ws.prepare(request)
        cid = f"ws-{uuid.uuid4().hex[:8]}"
        name, detail = self._infer_ws_client_info(request)
        with self._clients_lock:
            self._ws_clients.add(ws)
            self._ws_by_id[cid] = ws
            self._ws_meta[cid] = {
                "id": cid,
                "name": name,
                "kind": "extension",
                "detail": detail,
                "connected_at": datetime.now().strftime("%H:%M:%S"),
                "last_seen": time.time(),
            }
        if self._on_extension_status:
            self._on_extension_status(True)
        self._emit_clients_changed()
        self.safety.log_event("extension", "ws_connect", name, "ok", f"Browser extension connected ({cid})")

        state = self.safety.get_state()
        state["extension_connected"] = True
        state["connected_clients"] = self.get_connected_clients()
        await ws.send_str(json.dumps({"type": "hello", "client_id": cid, "state": state}, ensure_ascii=False))

        try:
            async for msg in ws:
                if msg.type != WSMsgType.TEXT:
                    continue
                try:
                    data = json.loads(msg.data)
                except Exception:
                    continue

                mtype = data.get("type")
                if mtype == "ping":
                    await ws.send_str(json.dumps({"type": "pong"}))
                elif mtype == "client_hello":
                    new_name = str(data.get("name", "")).strip()[:32]
                    new_detail = str(data.get("detail", "")).strip()[:24]
                    with self._clients_lock:
                        meta = self._ws_meta.get(cid)
                        if meta is not None:
                            if new_name:
                                meta["name"] = new_name
                            if new_detail:
                                meta["detail"] = new_detail
                            meta["last_seen"] = time.time()
                    self._emit_clients_changed()
                elif mtype == "browser_rpc_result":
                    rpc_id = str(data.get("rpc_id", ""))
                    fut = self._browser_rpc_futures.get(rpc_id)
                    if fut and not fut.done():
                        fut.set_result(data.get("result", {"ok": False, "error": "Empty result"}))
                elif mtype == "execute_action":
                    req_id = data.get("req_id")
                    action_dict = data.get("action_dict") or {}
                    res = await self.execute_action(action_dict, source="extension")
                    await ws.send_str(json.dumps({"type": "action_result", "req_id": req_id, "result": res}))
                elif mtype == "approval_decision":
                    aid = str(data.get("approval_id", ""))
                    approve = bool(data.get("approve", False))
                    self.resolve_approval(aid, approve, source="extension")
                    if not approve and data.get("disarm", False):
                        self.safety.emergency_stop("User denied action from extension")
                elif mtype == "emergency_stop":
                    self.safety.emergency_stop(str(data.get("reason", "Extension Emergency Stop")))
                elif mtype == "set_armed":
                    self.safety.set_armed(bool(data.get("armed", False)), source="extension")
                elif mtype == "browser_log":
                    self.safety.log_event(
                        "extension",
                        str(data.get("action", "browser")),
                        str(data.get("target", "")),
                        str(data.get("decision", "ok")),
                        str(data.get("reason", "")),
                    )
        finally:
            removed_name = ""
            with self._clients_lock:
                self._ws_clients.discard(ws)
                if cid in self._ws_by_id:
                    self._ws_by_id.pop(cid, None)
                    meta = self._ws_meta.pop(cid, None)
                    removed_name = str(meta.get("name", "extension")) if meta else "extension"
            if removed_name:
                if self._on_extension_status:
                    self._on_extension_status(self.extension_connected)
                self._emit_clients_changed()
                self.safety.log_event("extension", "ws_disconnect", removed_name, "ok", f"Browser extension disconnected ({cid})")

        return ws
