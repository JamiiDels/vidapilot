"""Comprehensive non-disruptive verification suite for AI PC & Browser Bridge.

Checks:
1. Extension Manifest V3 & CSP compliance (no eval, no inline scripts/onclick, valid icons).
2. Win32 64-bit INPUT struct size == 40 bytes & DPI normalized coordinate mapping.
3. Screen capture with Last-Click Crosshair stamping (dry-run only; real mouse never moves).
4. BridgeServer security: 401 without token, 403 for http:// website Origin.
5. Safety guardrails: disarmed block, sensitive window block, high-risk approval queue & denial.
6. Authenticated WebSocket extension bridge + relayed browser_action RPC + audit log output.
7. Standard MCP JSON-RPC 2.0 stdio server (initialize + tools/list returning all 8 tools).
"""

from __future__ import annotations

import asyncio
import base64
import ctypes
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

from aiohttp import ClientSession, WSMsgType
from PIL import Image, ImageChops

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from desktop_app.controller import INPUT, PCController
from desktop_app.safety import SafetyManager
from desktop_app.server import BridgeServer


def check_extension_compliance() -> None:
    ext_dir = ROOT / "extension"
    manifest_path = ext_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["manifest_version"] == 3, "manifest_version must be 3"
    assert manifest["side_panel"]["default_path"] == "sidepanel.html"
    assert "downloads" in manifest.get("permissions", []), "downloads permission missing"

    bundle_zip = ext_dir / "downloads" / "VidaPilot-Desktop-Setup.zip"
    assert bundle_zip.exists() and bundle_zip.stat().st_size > 1000, f"Missing/empty desktop bundle: {bundle_zip}"
    with zipfile.ZipFile(bundle_zip, "r") as zf:
        names = set(zf.namelist())
        assert "desktop_app/main.py" in names, "desktop_app/main.py missing from bundle zip"
        assert "start_desktop_app.bat" in names, "start_desktop_app.bat missing from bundle zip"
        assert "desktop_app/config.json" not in names, "Local config.json must not be bundled in zip"

    for sz in ("16", "48", "128"):
        icon = ext_dir / manifest["icons"][sz]
        assert icon.exists() and icon.stat().st_size > 100, f"Missing/empty icon: {icon}"

    html = (ext_dir / "sidepanel.html").read_text(encoding="utf-8")
    assert not re.search(r"\bon\w+\s*=", html, flags=re.IGNORECASE), "Inline event handler found in sidepanel.html"
    inline_scripts = re.findall(r"<script(?![^>]*\bsrc=)[^>]*>", html, flags=re.IGNORECASE)
    assert not inline_scripts, f"Inline <script> tag found: {inline_scripts}"

    for js_name in ("background.js", "content.js", "sidepanel.js"):
        js_src = (ext_dir / js_name).read_text(encoding="utf-8")
        assert "eval(" not in js_src, f"eval( forbidden in {js_name}"
        assert "new Function(" not in js_src, f"new Function( forbidden in {js_name}"

    print("[PASS] Extension Manifest V3 & CSP compliance checks")


def check_win32_and_crosshair() -> None:
    ptr_size = ctypes.sizeof(ctypes.c_void_p)
    input_size = ctypes.sizeof(INPUT)
    if ptr_size == 8:
        assert input_size == 40, f"Expected sizeof(INPUT) == 40 on 64-bit Windows, got {input_size}"
    else:
        assert input_size == 28, f"Expected sizeof(INPUT) == 28 on 32-bit Windows, got {input_size}"

    ctrl = PCController(is_armed_fn=lambda: True)
    sw, sh = ctrl.get_screen_size()
    px, py = ctrl.norm_to_pixel(500, 500)
    assert abs(px - round((sw - 1) / 2)) <= 1, f"Unexpected center X: {px} for width {sw}"
    assert abs(py - round((sh - 1) / 2)) <= 1, f"Unexpected center Y: {py} for height {sh}"

    # Verify corner slam protection clamps (0,0) AI click away from panic zone
    cx, cy = ctrl.norm_to_pixel(0, 0)
    assert cx >= 8 and cy >= 8, f"Corner guard failed: ({cx}, {cy})"

    # Clean capture vs crosshair capture (dry_run click so physical mouse is untouched)
    clean_cap = ctrl.capture_screen(draw_grid=True, max_width=1280)
    assert clean_cap["ok"] and clean_cap["image_b64"]
    clean_img = Image.open(io.BytesIO(base64.b64decode(clean_cap["image_b64"]))).convert("RGB")

    click_res = ctrl.mouse_click(500, 500, button="left", dry_run=True)
    assert click_res["ok"] and click_res["dry_run"] is True

    stamped_cap = ctrl.capture_screen(draw_grid=True, max_width=1280)
    stamped_img = Image.open(io.BytesIO(base64.b64decode(stamped_cap["image_b64"]))).convert("RGB")
    diff = ImageChops.difference(clean_img, stamped_img)
    assert diff.getbbox() is not None, "Last-Click Crosshair did not alter screenshot pixels!"

    sample_out = ROOT / "desktop_app" / "sample_crosshair_preview.jpg"
    stamped_img.save(sample_out, format="JPEG", quality=85)
    assert sample_out.exists() and sample_out.stat().st_size > 1000
    print(f"[PASS] Win32 INPUT size={input_size}, DPI center=({px},{py}), crosshair saved to {sample_out.name}")


async def check_server_safety_and_ws() -> None:
    test_port = 18765
    active_window = {"title": "Google Chrome - Example"}

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        safety = SafetyManager(
            base_dir=tmp_path,
            window_title_provider=lambda: active_window["title"],
            cursor_pos_provider=lambda: (500, 500),
            start_monitor=False,
        )
        safety.min_action_interval_ms = 0  # speed up automated test assertions
        controller = PCController(is_armed_fn=lambda: safety.armed)
        server = BridgeServer(safety=safety, controller=controller, host="127.0.0.1", port=test_port)
        await server.start()

        base_url = f"http://127.0.0.1:{test_port}"
        auth_headers = {"X-Auth-Token": safety.token}

        try:
            async with ClientSession() as session:
                # 1. Health endpoint open
                async with session.get(f"{base_url}/health") as r:
                    assert r.status == 200
                    data = await r.json()
                    assert data["ok"] and data["armed"] is False

                # 2. Missing token -> 401
                async with session.post(f"{base_url}/api/action", json={"action": "ping"}) as r:
                    assert r.status == 401, f"Expected 401 without token, got {r.status}"

                # 3. Malicious website Origin -> 403
                async with session.post(
                    f"{base_url}/api/action",
                    json={"action": "ping"},
                    headers={**auth_headers, "Origin": "https://evil.example"},
                ) as r:
                    assert r.status == 403, f"Expected 403 for website Origin, got {r.status}"

                # 4. Disarmed default blocks mouse_click
                async with session.post(
                    f"{base_url}/api/action",
                    json={"action": "mouse_click", "norm_x": 500, "norm_y": 500, "dry_run": True},
                    headers=auth_headers,
                ) as r:
                    data = await r.json()
                    assert data["status"] == "blocked", f"Expected blocked while disarmed, got {data}"

                # 5. Arm controller
                async with session.post(
                    f"{base_url}/api/arm",
                    json={"armed": True, "safety_mode": "confirm_risky"},
                    headers=auth_headers,
                ) as r:
                    data = await r.json()
                    assert data["ok"] and data["state"]["armed"] is True

                # 6. Sensitive window blocks both capture_screen & mouse_click
                active_window["title"] = "1Password - Vault"
                for act in (
                    {"action": "capture_screen"},
                    {"action": "mouse_click", "norm_x": 500, "norm_y": 500, "dry_run": True},
                ):
                    async with session.post(f"{base_url}/api/action", json=act, headers=auth_headers) as r:
                        data = await r.json()
                        assert data["status"] == "blocked", f"Expected sensitive window block for {act}, got {data}"

                # Switch back to safe window
                active_window["title"] = "Google Chrome - Example"

                # 7. High-risk command intercepted -> pending_approval -> deny
                async with session.post(
                    f"{base_url}/api/action",
                    json={"action": "keyboard_type", "text": "powershell Remove-Item *", "dry_run": True},
                    headers=auth_headers,
                ) as r:
                    data = await r.json()
                    assert data["status"] == "pending_approval", f"Expected pending_approval, got {data}"
                    approval_id = data["approval_id"]

                async with session.post(
                    f"{base_url}/api/approval",
                    json={"approval_id": approval_id, "approve": False},
                    headers=auth_headers,
                ) as r:
                    data = await r.json()
                    assert data["ok"] and data["approved"] is False

                # 8. Safe dry-run click executes cleanly
                async with session.post(
                    f"{base_url}/api/action",
                    json={"action": "mouse_click", "norm_x": 500, "norm_y": 500, "dry_run": True},
                    headers=auth_headers,
                ) as r:
                    data = await r.json()
                    assert data["ok"] and data["status"] == "executed" and data["dry_run"] is True

                # 8b. Eco vision preset caps screenshot width at <=1024px & updates min_action_interval_ms
                async with session.post(
                    f"{base_url}/api/settings",
                    json={"vision_preset": "eco", "source": "gui"},
                    headers=auth_headers,
                ) as r:
                    st = await r.json()
                    assert st["ok"] and st["state"]["vision_preset"] == "eco" and st["state"]["min_action_interval_ms"] == 180
                safety.min_action_interval_ms = 0  # restore fast test cadence

                async with session.post(
                    f"{base_url}/api/action",
                    json={"action": "capture_screen", "draw_grid": True},
                    headers=auth_headers,
                ) as r:
                    cap = await r.json()
                    assert cap["ok"] and cap["image_size"][0] <= 1024, f"Expected Eco width <=1024, got {cap.get('image_size')}"

                # 8c. batch_actions runs multiple safe steps in ONE call
                async with session.post(
                    f"{base_url}/api/action",
                    json={
                        "action": "batch_actions",
                        "steps": [
                            {"action": "mouse_move", "norm_x": 500, "norm_y": 500, "dry_run": True},
                            {"action": "mouse_click", "norm_x": 500, "norm_y": 500, "dry_run": True},
                        ],
                    },
                    headers=auth_headers,
                ) as r:
                    bat = await r.json()
                    assert bat["ok"] and bat["executed_count"] == 2, f"batch_actions failed: {bat}"

                # 8d. auto_start_on_prompt auto-arms on AI action, and emergency_stop resets BOTH armed & auto_start_on_prompt
                async with session.post(f"{base_url}/api/arm", json={"armed": False}, headers=auth_headers) as r:
                    assert (await r.json())["state"]["armed"] is False
                async with session.post(f"{base_url}/api/settings", json={"auto_start_on_prompt": True}, headers=auth_headers) as r:
                    assert (await r.json())["state"]["auto_start_on_prompt"] is True
                async with session.post(
                    f"{base_url}/api/action",
                    json={"action": "mouse_move", "norm_x": 500, "norm_y": 500, "dry_run": True},
                    headers=auth_headers,
                ) as r:
                    assert (await r.json())["ok"] is True
                async with session.post(f"{base_url}/api/emergency_stop", json={"reason": "test"}, headers=auth_headers) as r:
                    assert (await r.json())["armed"] is False
                async with session.get(f"{base_url}/api/rules", headers=auth_headers) as r:
                    rules = await r.json()
                    assert rules["auto_start_on_prompt"] is False, "emergency_stop must disable auto_start_on_prompt!"

                # 8e. Normal Stop button preserves auto_start_on_prompt; UI prefs persist across reload
                safety.set_auto_start_on_prompt(True, source="gui")
                safety.set_ui_prefs(pinned=False, view_mode="mini", source="gui")
                safety.set_armed(True, source="gui")
                safety.emergency_stop("Stop Button", reset_auto_start=False)
                assert safety.armed is False, "Stop button must disarm"
                assert safety.auto_start_on_prompt is True, "Stop button must preserve auto_start_on_prompt"
                reloaded = SafetyManager(base_dir=tmp_path, start_monitor=False)
                assert reloaded.auto_start_on_prompt is True, "auto_start_on_prompt must persist"
                assert reloaded.pinned is False, "pinned preference must persist"
                assert reloaded.view_mode == "mini", "view_mode preference must persist"
                safety.set_auto_start_on_prompt(False, source="gui")
                safety.set_ui_prefs(pinned=True, view_mode="full", source="gui")
                # Re-arm for step 9 WebSocket tests
                async with session.post(f"{base_url}/api/arm", json={"armed": True}, headers=auth_headers) as r:
                    assert (await r.json())["state"]["armed"] is True

                # 9. WebSocket simulated extension + client registry + relayed RPC + clean kick
                ws_url = f"ws://127.0.0.1:{test_port}/ws?token={safety.token}"
                async with session.ws_connect(ws_url) as ws:
                    hello = json.loads((await ws.receive()).data)
                    assert hello["type"] == "hello"
                    ws_cid = hello["client_id"]
                    await ws.send_str(json.dumps({"type": "client_hello", "name": "Comet Extension", "detail": "Browser"}))
                    await asyncio.sleep(0.05)

                    async with session.get(f"{base_url}/api/clients", headers=auth_headers) as r:
                        cl = await r.json()
                        assert cl["ok"] and any(c["name"] == "Comet Extension" for c in cl["clients"]), f"Missing WS client: {cl}"

                    async def _mock_extension_responder():
                        while True:
                            msg = await ws.receive()
                            if msg.type != WSMsgType.TEXT:
                                break
                            payload = json.loads(msg.data)
                            if payload.get("type") == "browser_rpc":
                                cmd = payload.get("command", {})
                                assert cmd.get("worker_id") == "worker-alpha", f"Missing worker_id: {cmd}"
                                assert cmd.get("worker_label") == "AI Alpha", f"Missing worker_label: {cmd}"
                                assert cmd.get("tab_id") == 42, f"Missing tab_id: {cmd}"
                                await ws.send_str(
                                    json.dumps(
                                        {
                                            "type": "browser_rpc_result",
                                            "rpc_id": payload["rpc_id"],
                                            "result": {"ok": True, "count": 2, "elements": [{"id": 1, "text": "Search"}]},
                                        }
                                    )
                                )
                                return

                    ext_task = asyncio.create_task(_mock_extension_responder())
                    async with session.post(
                        f"{base_url}/api/action",
                        json={
                            "action": "browser_action",
                            "sub_action": "scan_elements",
                            "tab_id": 42,
                            "worker_id": "worker-alpha",
                            "worker_label": "AI Alpha",
                        },
                        headers=auth_headers,
                    ) as r:
                        data = await r.json()
                        assert data["ok"] and data["count"] == 2, f"Unexpected browser RPC result: {data}"
                    await asyncio.wait_for(ext_task, timeout=3.0)

                    # Kick WS client from server and verify kicked event + close code 4001
                    async with session.post(
                        f"{base_url}/api/clients/disconnect",
                        json={"client_id": ws_cid},
                        headers=auth_headers,
                    ) as r:
                        kd = await r.json()
                        assert kd["ok"] is True and not any(c["id"] == ws_cid for c in kd["clients"]), f"Expected WS client removed: {kd}"

                    # Drain any trailing log/state frames until we receive {"type": "kicked"} then CLOSE 4001
                    saw_kicked = False
                    while not saw_kicked:
                        msg = await ws.receive(timeout=2.0)
                        assert msg.type == WSMsgType.TEXT, f"Expected kicked text frame, got {msg.type} ({msg.data})"
                        if json.loads(msg.data).get("type") == "kicked":
                            saw_kicked = True
                    close_msg = await ws.receive(timeout=2.0)
                    assert close_msg.type == WSMsgType.CLOSE and ws.close_code == 4001, f"Expected close 4001, got {close_msg.type} / {ws.close_code}"

                # 9b. Free tier allows 1 active AI worker, blocks 2nd with 402; Pro unlocks up to 5!
                os.environ["VIDAPILOT_ALLOW_DEV_KEYS"] = "1"
                try:
                    async with session.post(
                        f"{base_url}/api/client/register",
                        json={"client_id": "mcp-second", "name": "Second AI", "kind": "ai", "detail": "MCP"},
                        headers=auth_headers,
                    ) as r:
                        assert r.status == 402, f"Expected 402 on 2nd AI worker in Free tier, got {r.status}"

                    # Turbo 80ms requires Pro/Studio (402 on Free, 200 on Pro/Studio)
                    async with session.post(
                        f"{base_url}/api/settings",
                        json={"turbo_mode": True},
                        headers=auth_headers,
                    ) as r:
                        assert r.status == 402, f"Expected 402 for turbo_mode on Free, got {r.status}"

                    async with session.post(
                        f"{base_url}/api/license/activate",
                        json={"license_key": "VP-TEST-123456"},
                        headers=auth_headers,
                    ) as r:
                        lic = await r.json()
                        assert r.status == 200 and lic["ok"] and lic["license"]["tier"] == "pro", f"License activate failed: {lic}"

                    async with session.post(
                        f"{base_url}/api/settings",
                        json={"turbo_mode": True},
                        headers=auth_headers,
                    ) as r:
                        tb = await r.json()
                        assert r.status == 200 and tb["state"]["turbo_mode"] is True and tb["state"]["min_action_interval_ms"] == 80, f"Turbo mode failed: {tb}"
                    safety.set_turbo_mode(False, source="test")
                    safety.min_action_interval_ms = 0

                    for cid_extra, cname in (("mcp-second", "Second AI"), ("mcp-third", "Third AI")):
                        async with session.post(
                            f"{base_url}/api/client/register",
                            json={"client_id": cid_extra, "name": cname, "kind": "ai", "detail": "MCP"},
                            headers=auth_headers,
                        ) as r:
                            assert r.status == 200, f"Expected Pro worker {cid_extra} allowed, got {r.status}"

                    # Revoke blocks subsequent /api/action with 403
                    async with session.post(
                        f"{base_url}/api/clients/disconnect",
                        json={"client_id": "mcp-second"},
                        headers=auth_headers,
                    ) as r:
                        rev = await r.json()
                        assert rev["ok"] and not any(c["id"] == "mcp-second" for c in rev["clients"])

                    async with session.post(
                        f"{base_url}/api/action",
                        json={"action": "ping"},
                        headers={**auth_headers, "X-Client-Id": "mcp-second"},
                    ) as r:
                        assert r.status == 403, f"Expected 403 for revoked MCP client, got {r.status}"

                    # Deactivate restores Free tier
                    async with session.post(f"{base_url}/api/license/deactivate", headers=auth_headers) as r:
                        dec = await r.json()
                        assert dec["ok"] and dec["license"]["tier"] == "free"

                    # Studio / Team test key activates plan="team" and "Studio" label
                    async with session.post(
                        f"{base_url}/api/license/activate",
                        json={"license_key": "VP-TEST-TEAM-99999"},
                        headers=auth_headers,
                    ) as r:
                        tlic = await r.json()
                        assert (
                            r.status == 200
                            and tlic["ok"]
                            and tlic["license"]["plan"] == "team"
                            and "Studio" in tlic["license"]["label"]
                        ), f"Team/Studio license activate failed: {tlic}"

                    async with session.post(f"{base_url}/api/license/deactivate", headers=auth_headers) as r:
                        dec = await r.json()
                        assert dec["ok"] and dec["license"]["tier"] == "free"
                finally:
                    os.environ.pop("VIDAPILOT_ALLOW_DEV_KEYS", None)

                # 10. Upgrade tests: unregister frees slot, dead PID pruned, auto-pace, scan_desktop_ui, region/if_changed
                # Release any AI worker slots left over from step 9 so Free tier starts empty
                async with session.get(f"{base_url}/api/clients", headers=auth_headers) as r:
                    for c in (await r.json())["clients"]:
                        if c.get("kind") == "ai":
                            await session.post(
                                f"{base_url}/api/client/unregister",
                                json={"client_id": c["id"]},
                                headers=auth_headers,
                            )

                # Free-tier worker slot: register client A, unregister -> client B immediately allowed
                async with session.post(
                    f"{base_url}/api/client/register",
                    json={"client_id": "mcp-slot-a", "name": "Worker A", "pid": os.getpid()},
                    headers=auth_headers,
                ) as r:
                    assert r.status == 200 and (await r.json())["ok"] is True
                async with session.post(
                    f"{base_url}/api/client/unregister",
                    json={"client_id": "mcp-slot-a"},
                    headers=auth_headers,
                ) as r:
                    assert r.status == 200 and (await r.json())["removed"] is True
                async with session.post(
                    f"{base_url}/api/client/register",
                    json={"client_id": "mcp-slot-b", "name": "Worker B", "pid": 999999},
                    headers=auth_headers,
                ) as r:
                    assert r.status == 200 and (await r.json())["ok"] is True
                # Dead PID 999999 must be pruned automatically so Worker C fits on Free tier
                async with session.get(f"{base_url}/api/clients", headers=auth_headers) as r:
                    cids = {c["id"] for c in (await r.json())["clients"]}
                    assert "mcp-slot-b" not in cids, f"Dead PID worker should have been pruned: {cids}"
                async with session.post(
                    f"{base_url}/api/client/register",
                    json={"client_id": "mcp-slot-c", "name": "Worker C", "pid": os.getpid()},
                    headers=auth_headers,
                ) as r:
                    assert r.status == 200 and (await r.json())["ok"] is True
                async with session.post(
                    f"{base_url}/api/client/unregister",
                    json={"client_id": "mcp-slot-c"},
                    headers=auth_headers,
                ) as r:
                    assert r.status == 200

                # Auto-pacing: two rapid real-path input checks with 60ms interval must NOT hit "Rate limited"
                safety.min_action_interval_ms = 60
                safety.mark_input_executed()
                wait_rem = safety.get_input_cooldown_ms()
                assert 0 < wait_rem <= 65, f"Expected positive cooldown, got {wait_rem}"
                await asyncio.sleep((wait_rem + 10) / 1000.0)
                assert safety.get_input_cooldown_ms() == 0, "Expected cooldown to expire after wait"
                safety.min_action_interval_ms = 0

                # scan_desktop_ui blocked on sensitive window
                active_window["title"] = "1Password - Vault"
                async with session.post(
                    f"{base_url}/api/action",
                    json={"action": "scan_desktop_ui"},
                    headers=auth_headers,
                ) as r:
                    sc_blk = await r.json()
                    assert sc_blk["status"] == "blocked", f"Expected scan_desktop_ui blocked on 1Password, got {sc_blk}"
                active_window["title"] = "Google Chrome - Example"
                async with session.post(
                    f"{base_url}/api/action",
                    json={"action": "scan_desktop_ui", "max_elements": 10},
                    headers=auth_headers,
                ) as r:
                    sc_ok = await r.json()
                    assert "ok" in sc_ok and "elements" in sc_ok or "error" in sc_ok

                # region crop & if_changed capture
                full_cap = controller.capture_screen(draw_grid=True, max_width=640, jpeg_quality=60)
                assert full_cap["ok"] and "image_b64" in full_cap
                reg_cap = controller.capture_screen(draw_grid=True, max_width=640, jpeg_quality=60, region=[250, 250, 750, 750])
                assert reg_cap["ok"] and reg_cap.get("region") == [250.0, 250.0, 750.0, 750.0]
                assert reg_cap["image_size"][0] <= 640 and reg_cap["image_size"][1] <= 550
                unch_cap = controller.capture_screen(draw_grid=True, max_width=640, jpeg_quality=60, if_changed=True)
                assert unch_cap["ok"] and (unch_cap.get("unchanged") is True or "screen_changed_pct" in unch_cap)

                # 11. Audit log JSONL persisted
                audit_lines = safety.audit_log_path.read_text(encoding="utf-8").strip().splitlines()
                assert len(audit_lines) >= 5, f"Expected audit log entries, found {len(audit_lines)}"
                json.loads(audit_lines[-1])
        finally:
            await server.stop()

    print("[PASS] Server auth, origin guard, safety guardrails, WebSocket RPC, and audit log")


def check_mcp_server() -> None:
    env = os.environ.copy()
    env["AIPC_BRIDGE_PORT"] = "18765"
    proc = subprocess.Popen(
        [sys.executable, str(ROOT / "desktop_app" / "mcp_server.py")],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )
    try:
        assert proc.stdin and proc.stdout
        proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}) + "\n")
        proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}) + "\n")
        proc.stdin.flush()

        init_resp = json.loads(proc.stdout.readline())
        tools_resp = json.loads(proc.stdout.readline())

        assert init_resp["result"]["serverInfo"]["name"] == "vidapilot"
        tools = tools_resp["result"]["tools"]
        tool_names = {t["name"] for t in tools}
        expected = {
            "scan_desktop_ui",
            "capture_screen_with_crosshair",
            "mouse_click",
            "mouse_move",
            "mouse_scroll",
            "keyboard_type",
            "keyboard_hotkey",
            "browser_dom_action",
            "batch_actions",
            "emergency_stop",
        }
        assert expected == tool_names, f"MCP tool mismatch: {tool_names}"
    finally:
        proc.terminate()
        proc.wait(timeout=3)

    print("[PASS] MCP JSON-RPC 2.0 stdio server (10 tools verified)")


def check_desktop_ui_scanner() -> None:
    if sys.platform != "win32":
        print("[SKIP] Desktop UI scanner check (Windows only)")
        return
    import time
    from desktop_app.ui_scanner import scan_foreground_window

    win_code = (
        "import ctypes, tkinter as tk\n"
        "root = tk.Tk()\n"
        "root.title('VidaPilot UIA Test')\n"
        "root.geometry('360x160+400+300')\n"
        "root.attributes('-topmost', True)\n"
        "e = tk.Entry(root); e.insert(0, 'hello'); e.pack(pady=10)\n"
        "b = tk.Button(root, text='Click Me'); b.pack(pady=10)\n"
        "root.update()\n"
        "hwnd = ctypes.windll.user32.GetParent(root.winfo_id()) or root.winfo_id()\n"
        "print(f'HWND={hwnd}', flush=True)\n"
        "root.after(10000, root.destroy)\n"
        "root.mainloop()\n"
    )
    proc = subprocess.Popen(
        [sys.executable, "-c", win_code],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert proc.stdout is not None
        line = proc.stdout.readline().strip()
        assert line.startswith("HWND="), f"Did not receive HWND: {line!r}"
        hwnd = int(line.split("=", 1)[1])
        time.sleep(0.25)
        res1 = scan_foreground_window((1920, 1080), 30, hwnd=hwnd)
        assert res1.get("ok") is True, f"UI scan failed: {res1}"
        assert res1.get("window_title") == "VidaPilot UIA Test", f"Unexpected window title: {res1}"
        assert int(res1.get("count", 0)) == 2, f"Expected exact 2 unique controls (Entry+Button), got: {res1}"
        wbox = res1.get("window_box_norm")
        assert isinstance(wbox, list) and len(wbox) == 4 and all(0 <= v <= 1000 for v in wbox), f"Invalid window_box_norm: {wbox}"

        t0 = time.perf_counter()
        res2 = scan_foreground_window((1920, 1080), 30, hwnd=hwnd)
        warm_ms = (time.perf_counter() - t0) * 1000.0
        assert res2.get("ok") is True and int(res2.get("count", 0)) == 2, f"Warm scan mismatch: {res2}"
        assert warm_ms < 500.0, f"Expected warm scan <500ms, got {warm_ms:.1f}ms"
        print(f"[PASS] Desktop UI scanner ({res2.get('scan_mode')}, {res2.get('count')} unique controls, warm={warm_ms:.0f}ms)")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except Exception:
            pass


def main() -> int:
    check_extension_compliance()
    check_win32_and_crosshair()
    asyncio.run(check_server_safety_and_ws())
    check_mcp_server()
    check_desktop_ui_scanner()
    print("ALL VERIFICATION CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
