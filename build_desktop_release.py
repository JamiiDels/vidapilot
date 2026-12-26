"""Build the downloadable VidaPilot Desktop Companion package.

Outputs two copies:
- dist/VidaPilot-Desktop-Setup.zip (for GitHub Releases / company hosting)
- extension/downloads/VidaPilot-Desktop-Setup.zip (bundled fallback for immediate download)
"""

from __future__ import annotations

import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parent
DIST_ZIP = ROOT / "dist" / "VidaPilot-Desktop-Setup.zip"
EXT_ZIP = ROOT / "extension" / "downloads" / "VidaPilot-Desktop-Setup.zip"

ENABLE_LAUNCH_BAT = """@echo off
title Enable Browser Launch (vidapilot://)
cd /d "%~dp0"
python "%~dp0desktop_app\\register_protocol.py"
echo.
pause
"""

INSTALL_INSTRUCTIONS = """VidaPilot — Desktop Companion Setup
===================================

1. Extract this entire ZIP folder somewhere permanent (for example: D:\\VidaPilot).
2. Double-click start_desktop_app.bat to launch VidaPilot.
   - Requires Python 3.10+ with tkinter, Pillow, and aiohttp.
   - Always launches Protected / Standby (disarmed) by default.
3. Click "Copy" inside VidaPilot -> open the browser extension Side Panel -> paste Token -> click "Pair".
4. (Optional) Double-click enable_browser_launch.bat once (no admin required) to let the
   extension's "Open Installed App" button launch VidaPilot via vidapilot://.

Safety Kill-Switches:
- Press F12 anytime to stop immediately.
- Press Ctrl+Alt+S anytime to stop immediately.
- Slam your mouse into the top-left corner (0, 0) to disarm instantly.

Support & Custom Tools: francisdeliso28@gmail.com
"""

EXCLUDED_FILES = {"config.json", "audit_log.jsonl", "sample_crosshair_preview.jpg"}


def build_zip(out_path: Path) -> int:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    for pattern in ("AI-PC-Bridge-*.zip", "DeskPilot-*.zip"):
        for old_zip in out_path.parent.glob(pattern):
            try:
                old_zip.unlink()
            except Exception:
                pass

    count = 0
    with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        desktop_dir = ROOT / "desktop_app"
        for fpath in sorted(desktop_dir.glob("*.py")):
            if fpath.name in EXCLUDED_FILES:
                continue
            zf.write(fpath, f"desktop_app/{fpath.name}")
            count += 1
        for icon_name in (
            "app_icon.png",
            "app_icon.ico",
            "app_icon_pro.png",
            "app_icon_pro.ico",
            "app_icon_studio.png",
            "app_icon_studio.ico",
        ):
            ipath = desktop_dir / icon_name
            if ipath.exists():
                zf.write(ipath, f"desktop_app/{icon_name}")
                count += 1

        launcher = ROOT / "start_desktop_app.bat"
        if launcher.exists():
            zf.write(launcher, "start_desktop_app.bat")
            count += 1

        zf.writestr("enable_browser_launch.bat", ENABLE_LAUNCH_BAT.replace("\n", "\r\n"))
        zf.writestr("INSTALL_INSTRUCTIONS.txt", INSTALL_INSTRUCTIONS.replace("\n", "\r\n"))
        count += 2
    return count


def main() -> int:
    for target in (DIST_ZIP, EXT_ZIP):
        n = build_zip(target)
        size_kb = target.stat().st_size / 1024.0
        print(f"Built {target} ({n} files, {size_kb:.1f} KB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
