"""Register or unregister the non-admin `vidapilot://` custom URI scheme.

Allows the Chrome / Edge extension's "Open Desktop App" button to launch the
local Windows companion app without administrator rights (HKCU).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

try:
    import winreg
except ImportError:  # pragma: no cover
    winreg = None


SCHEME = "vidapilot"
REG_ROOT_PATH = rf"Software\Classes\{SCHEME}"


def _launcher_command() -> str:
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" "%1"'
    root_dir = Path(__file__).resolve().parent.parent
    bat_path = root_dir / "start_desktop_app.bat"
    if bat_path.exists():
        return f'cmd.exe /c ""{bat_path}" "%1""'
    main_py = Path(__file__).resolve().parent / "main.py"
    return f'"{sys.executable}" "{main_py}" "%1"'


def register_uri_scheme() -> tuple[bool, str]:
    if winreg is None:
        return False, "winreg is only available on Windows."
    try:
        cmd = _launcher_command()
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, REG_ROOT_PATH) as key:
            winreg.SetValueEx(key, "", 0, winreg.REG_SZ, "URL:VidaPilot Protocol")
            winreg.SetValueEx(key, "URL Protocol", 0, winreg.REG_SZ, "")
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"{REG_ROOT_PATH}\shell\open\command") as cmd_key:
            winreg.SetValueEx(cmd_key, "", 0, winreg.REG_SZ, cmd)
        return True, f"Registered {SCHEME}:// -> {cmd}"
    except Exception as exc:
        return False, f"Failed to register {SCHEME}://: {exc}"


def _delete_tree(root, path: str) -> None:
    with winreg.OpenKey(root, path, 0, winreg.KEY_ALL_ACCESS) as key:
        while True:
            try:
                sub = winreg.EnumKey(key, 0)
            except OSError:
                break
            _delete_tree(root, f"{path}\\{sub}")
    winreg.DeleteKey(root, path)


def unregister_uri_scheme() -> tuple[bool, str]:
    if winreg is None:
        return False, "winreg is only available on Windows."
    try:
        _delete_tree(winreg.HKEY_CURRENT_USER, REG_ROOT_PATH)
        return True, f"Removed {SCHEME}:// URI scheme."
    except FileNotFoundError:
        return True, f"{SCHEME}:// was not registered."
    except Exception as exc:
        return False, f"Failed to remove {SCHEME}://: {exc}"


def check_uri_scheme() -> tuple[bool, str]:
    if winreg is None:
        return False, "winreg is only available on Windows."
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf"{REG_ROOT_PATH}\shell\open\command") as key:
            val, _ = winreg.QueryValueEx(key, "")
            return True, str(val)
    except FileNotFoundError:
        return False, "Not registered"
    except Exception as exc:
        return False, str(exc)


def main() -> int:
    parser = argparse.ArgumentParser(description="Manage vidapilot:// URI protocol registration")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--unregister", action="store_true", help="Remove protocol registration")
    group.add_argument("--check", action="store_true", help="Check current registration")
    args = parser.parse_args()

    if args.unregister:
        ok, msg = unregister_uri_scheme()
    elif args.check:
        ok, msg = check_uri_scheme()
    else:
        ok, msg = register_uri_scheme()
    print(msg)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
