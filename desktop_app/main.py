"""Entry point for AI PC & Browser Bridge desktop companion app.

Supports GUI mode (default, Always-on-Top Safety HUD) and --headless mode.
"""

from __future__ import annotations

import argparse
import asyncio
import signal
import socket
import sys
import threading
from pathlib import Path
from typing import Optional

# Support running directly as `python desktop_app/main.py`
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from desktop_app.controller import PCController
from desktop_app.licensing import LicenseManager
from desktop_app.safety import SafetyManager
from desktop_app.server import BridgeServer


def _port_in_use(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.3)
        return s.connect_ex((host, port)) == 0


async def _run_headless(host: str, port: int) -> int:
    safety = SafetyManager(start_monitor=True)
    license_mgr = LicenseManager(base_dir=safety.base_dir)
    controller = PCController(is_armed_fn=lambda: safety.armed)
    server = BridgeServer(safety=safety, controller=controller, host=host, port=port, license_mgr=license_mgr)
    await server.start()

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig_name in ("SIGINT", "SIGTERM"):
        sig = getattr(signal, sig_name, None)
        if sig is not None:
            try:
                loop.add_signal_handler(sig, stop_event.set)
            except NotImplementedError:
                pass

    print(f"VidaPilot running headless on http://{host}:{port}")
    print(f"Pairing token stored in: {safety.config_path}")
    print("Initial state: DISARMED (safe). Press Ctrl+C to stop.")
    try:
        while not stop_event.is_set():
            await asyncio.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        await server.stop()
        safety.stop_kill_switch_monitor()
    return 0


def _run_gui(host: str, port: int, initial_mode: str = "full") -> int:
    from desktop_app.app_gui import SafetyHUDApp

    safety = SafetyManager(start_monitor=True)
    license_mgr = LicenseManager(base_dir=safety.base_dir)
    hud_ref: dict[str, Optional[SafetyHUDApp]] = {"hud": None}

    def _on_click_ripple(px: int, py: int) -> None:
        if hud_ref["hud"] is not None:
            hud_ref["hud"].flash_click_ring(px, py)

    def _on_ext_status(connected: bool) -> None:
        if hud_ref["hud"] is not None:
            hud_ref["hud"].set_extension_status(connected)

    def _on_preview_updated() -> None:
        if hud_ref["hud"] is not None:
            hud_ref["hud"].schedule_preview_update()

    def _on_clients_changed(clients: list[dict]) -> None:
        if hud_ref["hud"] is not None:
            hud_ref["hud"].set_connected_clients(clients)

    def _on_arm_requested(client_name: str, action_name: str) -> None:
        if hud_ref["hud"] is not None:
            hud_ref["hud"].notify_arm_requested(client_name, action_name)

    def _on_license_changed(_lic: dict) -> None:
        if hud_ref["hud"] is not None:
            hud_ref["hud"].notify_license_changed()

    controller = PCController(
        is_armed_fn=lambda: safety.armed,
        on_click_ripple=_on_click_ripple,
    )
    server = BridgeServer(
        safety=safety,
        controller=controller,
        host=host,
        port=port,
        on_extension_status=_on_ext_status,
        on_preview_updated=_on_preview_updated,
        on_clients_changed=_on_clients_changed,
        on_arm_requested=_on_arm_requested,
        on_license_changed=_on_license_changed,
        license_mgr=license_mgr,
    )

    loop = asyncio.new_event_loop()
    started = threading.Event()
    server_err: dict[str, Optional[Exception]] = {"err": None}

    def _server_thread() -> None:
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(server.start())
        except Exception as exc:
            server_err["err"] = exc
            started.set()
            return
        started.set()
        loop.run_forever()
        try:
            loop.run_until_complete(server.stop())
        finally:
            loop.close()

    t = threading.Thread(target=_server_thread, name="BridgeServerThread", daemon=True)
    t.start()
    started.wait(timeout=5.0)
    if server_err["err"] is not None:
        print(f"Failed to start local server on {host}:{port}: {server_err['err']}", file=sys.stderr)
        safety.stop_kill_switch_monitor()
        return 1

    def _shutdown() -> None:
        safety.stop_kill_switch_monitor()
        if loop.is_running():
            loop.call_soon_threadsafe(loop.stop)
        t.join(timeout=2.0)

    hud = SafetyHUDApp(
        safety=safety,
        controller=controller,
        server=server,
        port=port,
        on_close=_shutdown,
        initial_mode=initial_mode,
        license_mgr=license_mgr,
    )
    hud_ref["hud"] = hud
    if sys.platform == "win32":
        def _prewarm_uia() -> None:
            try:
                from desktop_app.ui_scanner import prewarm_ui_scanner

                prewarm_ui_scanner()
            except Exception:
                pass

        threading.Thread(
            target=_prewarm_uia,
            name="UIAPrewarmBootstrap",
            daemon=True,
        ).start()
    if sys.platform == "win32" and getattr(sys, "frozen", False):
        def _auto_register_windows() -> None:
            try:
                from desktop_app.register_protocol import (
                    ensure_windows_shortcuts,
                    register_uri_scheme,
                )

                register_uri_scheme()
                ensure_windows_shortcuts(create_desktop=False)
            except Exception:
                pass

        threading.Thread(
            target=_auto_register_windows,
            name="WindowsIntegrationThread",
            daemon=True,
        ).start()
    hud.run()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="AI PC & Browser Bridge Desktop App")
    parser.add_argument("--headless", action="store_true", help="Run without Tkinter GUI")
    parser.add_argument("--mcp", action="store_true", help="Run as standalone MCP stdio server")
    parser.add_argument("--mini", action="store_true", help="Launch GUI directly in compact Mini Mode")
    parser.add_argument("--host", default="127.0.0.1", help="Loopback bind host")
    parser.add_argument("--port", type=int, default=8765, help="Server port (default: 8765)")
    # Allow trailing URI arg passed by Windows vidapilot://launch
    parser.add_argument("uri", nargs="?", default=None, help=argparse.SUPPRESS)
    args = parser.parse_args()

    if args.mcp:
        from desktop_app import mcp_server
        return mcp_server.main()

    if _port_in_use(args.host, args.port):
        print(f"AI PC & Browser Bridge is already running on {args.host}:{args.port}.")
        return 0

    if args.headless:
        return asyncio.run(_run_headless(args.host, args.port))
    return _run_gui(args.host, args.port, initial_mode="mini" if args.mini else "full")


if __name__ == "__main__":
    raise SystemExit(main())
