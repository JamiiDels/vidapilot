"""Build standalone 1-click Windows executable: dist/VidaPilot.exe."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent


def main() -> int:
    icon_ico = ROOT / "desktop_app" / "app_icon.ico"
    icon_png = ROOT / "desktop_app" / "app_icon.png"
    entry = ROOT / "desktop_app" / "main.py"

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--windowed",
        "--name",
        "VidaPilot",
        "--icon",
        str(icon_ico),
        "--add-data",
        f"{icon_png};desktop_app",
        "--add-data",
        f"{icon_ico};desktop_app",
        "--add-data",
        f"{ROOT / 'desktop_app' / 'app_icon_pro.png'};desktop_app",
        "--add-data",
        f"{ROOT / 'desktop_app' / 'app_icon_pro.ico'};desktop_app",
        "--add-data",
        f"{ROOT / 'desktop_app' / 'app_icon_studio.png'};desktop_app",
        "--add-data",
        f"{ROOT / 'desktop_app' / 'app_icon_studio.ico'};desktop_app",
        "--hidden-import",
        "aiohttp",
        "--hidden-import",
        "PIL",
        "--hidden-import",
        "PIL.ImageGrab",
        "--hidden-import",
        "PIL.ImageTk",
        "--hidden-import",
        "PIL.ImageFilter",
        "--hidden-import",
        "desktop_app.mcp_server",
        "--hidden-import",
        "desktop_app.licensing",
        "--hidden-import",
        "desktop_app.paths",
        "--hidden-import",
        "desktop_app.ui_scanner",
        str(entry),
    ]
    print("Running:", " ".join(cmd))
    res = subprocess.run(cmd, cwd=str(ROOT))
    if res.returncode != 0:
        return res.returncode

    exe_path = ROOT / "dist" / "VidaPilot.exe"
    if exe_path.exists():
        size_mb = exe_path.stat().st_size / (1024.0 * 1024.0)
        print(f"Built {exe_path} ({size_mb:.2f} MB)")
        return 0
    print("Expected EXE not found:", exe_path, file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
