"""Build standalone Windows installer: dist/VidaPilot-Setup-1.0.0.exe via NSIS (open-source, commercial-friendly)."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent
NSI_PATH = ROOT / "installer" / "VidaPilot.nsi"
EXE_PATH = ROOT / "dist" / "VidaPilot.exe"
INSTALLER_PATH = ROOT / "dist" / "VidaPilot-Setup-1.0.0.exe"


def find_makensis() -> Path | None:
    on_path = shutil.which("makensis") or shutil.which("makensis.exe")
    if on_path:
        return Path(on_path)
    candidates = [
        Path(r"C:\Program Files (x86)\NSIS\makensis.exe"),
        Path(r"C:\Program Files\NSIS\makensis.exe"),
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "NSIS" / "makensis.exe",
    ]
    for cand in candidates:
        if cand.is_file():
            return cand
    return None


def main() -> int:
    makensis = find_makensis()
    if makensis is None:
        print("NSIS (makensis.exe) not found.", file=sys.stderr)
        return 1

    if not EXE_PATH.is_file():
        print(f"{EXE_PATH} missing; running build_exe.py first...")
        res = subprocess.run([sys.executable, str(ROOT / "build_exe.py")], cwd=str(ROOT))
        if res.returncode != 0:
            return res.returncode

    cmd = [str(makensis), "/V3", str(NSI_PATH)]
    print("Running:", " ".join(cmd))
    res = subprocess.run(cmd, cwd=str(ROOT))
    if res.returncode != 0:
        return res.returncode

    if INSTALLER_PATH.is_file():
        size_mb = INSTALLER_PATH.stat().st_size / (1024.0 * 1024.0)
        print(f"Built {INSTALLER_PATH} ({size_mb:.2f} MB)")
        return 0
    print("Expected installer not found:", INSTALLER_PATH, file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
