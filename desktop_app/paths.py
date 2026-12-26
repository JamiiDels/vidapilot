"""Frozen-safe resource and writable user-data directory helpers for VidaPilot."""

from __future__ import annotations

import os
import sys
from pathlib import Path


def is_frozen() -> bool:
    """Return True when running from a PyInstaller-bundled executable."""
    return bool(getattr(sys, "frozen", False))


def get_resource_dir() -> Path:
    """Return directory containing read-only bundled assets (icons, etc.)."""
    if is_frozen():
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            cand = Path(meipass) / "desktop_app"
            if cand.exists():
                return cand
            return Path(meipass)
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def get_data_dir() -> Path:
    """Return writable directory for config.json, license.json, and audit_log.jsonl."""
    if is_frozen():
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "VidaPilot"
        base.mkdir(parents=True, exist_ok=True)
        return base
    return Path(__file__).resolve().parent
