"""Build store-compliant MV3 ZIP for Chrome Web Store & Microsoft Edge Add-ons.

Strictly includes only runtime extension files and PNG icons.
Excludes generate_icons.py and downloads/VidaPilot-Desktop-Setup.zip
(.py/.bat/.exe/nested .zip files are rejected during browser store review).
"""

from __future__ import annotations

import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parent
EXT_DIR = ROOT / "extension"
OUT_ZIP = ROOT / "dist" / "VidaPilot-Extension-Store.zip"

ALLOWED_TOP_FILES = (
    "manifest.json",
    "background.js",
    "content.js",
    "sidepanel.html",
    "sidepanel.css",
    "sidepanel.js",
)

FORBIDDEN_EXTS = {".py", ".bat", ".exe", ".msi", ".zip", ".ps1", ".cmd"}


def main() -> int:
    OUT_ZIP.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with zipfile.ZipFile(OUT_ZIP, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name in ALLOWED_TOP_FILES:
            fpath = EXT_DIR / name
            if not fpath.exists():
                raise FileNotFoundError(f"Missing required extension file: {fpath}")
            zf.write(fpath, name)
            count += 1

        icons_dir = EXT_DIR / "icons"
        for ipath in sorted(icons_dir.glob("*.png")):
            zf.write(ipath, f"icons/{ipath.name}")
            count += 1

    # Strict audit check
    with zipfile.ZipFile(OUT_ZIP, "r") as zf:
        names = zf.namelist()
        bad = [n for n in names if Path(n).suffix.lower() in FORBIDDEN_EXTS]
        if bad:
            raise RuntimeError(f"Forbidden files found in store zip: {bad}")

    size_kb = OUT_ZIP.stat().st_size / 1024.0
    print(f"Built store-ready {OUT_ZIP} ({count} files, {size_kb:.1f} KB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
