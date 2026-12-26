"""Register or unregister the non-admin `vidapilot://` custom URI scheme.

Allows the Chrome / Edge extension's "Open Desktop App" button to launch the
local Windows companion app without administrator rights (HKCU).
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

try:
    import winreg
except ImportError:  # pragma: no cover
    winreg = None


SCHEME = "vidapilot"
REG_ROOT_PATH = rf"Software\Classes\{SCHEME}"


def _launcher_command(exe_override: Path | None = None) -> str:
    if exe_override is not None:
        return f'"{exe_override}" "%1"'
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" "%1"'
    main_py = Path(__file__).resolve().parent / "main.py"
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    if pythonw.exists():
        return f'"{pythonw}" "{main_py}" "%1"'
    return f'"{sys.executable}" "{main_py}" "%1"'


def _default_icon(exe_override: Path | None = None) -> str:
    if exe_override is not None:
        return f'"{exe_override}",0'
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}",0'
    ico = Path(__file__).resolve().parent / "app_icon.ico"
    return str(ico)


def register_uri_scheme(exe_override: Path | None = None) -> tuple[bool, str]:
    if winreg is None:
        return False, "winreg is only available on Windows."
    try:
        cmd = _launcher_command(exe_override=exe_override)
        icon = _default_icon(exe_override=exe_override)
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, REG_ROOT_PATH) as key:
            winreg.SetValueEx(key, "", 0, winreg.REG_SZ, "URL:VidaPilot Protocol")
            winreg.SetValueEx(key, "URL Protocol", 0, winreg.REG_SZ, "")
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"{REG_ROOT_PATH}\DefaultIcon") as icon_key:
            winreg.SetValueEx(icon_key, "", 0, winreg.REG_SZ, icon)
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"{REG_ROOT_PATH}\shell\open\command") as cmd_key:
            winreg.SetValueEx(cmd_key, "", 0, winreg.REG_SZ, cmd)
        return True, f"Registered {SCHEME}:// -> {cmd}"
    except Exception as exc:
        return False, f"Failed to register {SCHEME}://: {exc}"


def _ps_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def ensure_windows_shortcuts(
    create_desktop: bool = False,
    exe_override: Path | None = None,
) -> tuple[bool, str]:
    """Create or update Start Menu (and optional Desktop) shortcuts for VidaPilot."""
    if sys.platform != "win32":
        return False, "Windows only"
    try:
        if exe_override is not None or getattr(sys, "frozen", False):
            target = str((exe_override or Path(sys.executable)).resolve())
            arguments = ""
            icon = f"{target},0"
            workdir = str(Path(target).parent)
        else:
            main_py = (Path(__file__).resolve().parent / "main.py").resolve()
            pythonw = Path(sys.executable).with_name("pythonw.exe")
            target = str(pythonw if pythonw.exists() else Path(sys.executable))
            arguments = f'"{main_py}"'
            icon = str((Path(__file__).resolve().parent / "app_icon.ico").resolve())
            workdir = str(main_py.parent.parent)

        appdata = Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))
        start_menu_dir = appdata / "Microsoft" / "Windows" / "Start Menu" / "Programs"
        start_menu_dir.mkdir(parents=True, exist_ok=True)
        paths = [start_menu_dir / "VidaPilot.lnk"]
        if create_desktop:
            desktop_dir = Path(os.environ.get("USERPROFILE") or Path.home()) / "Desktop"
            if desktop_dir.exists():
                paths.append(desktop_dir / "VidaPilot.lnk")

        lines = ["$ws = New-Object -ComObject WScript.Shell"]
        for lnk in paths:
            lines.extend(
                [
                    f"$s = $ws.CreateShortcut({_ps_quote(str(lnk))})",
                    f"$s.TargetPath = {_ps_quote(target)}",
                    f"$s.Arguments = {_ps_quote(arguments)}",
                    f"$s.WorkingDirectory = {_ps_quote(workdir)}",
                    f"$s.IconLocation = {_ps_quote(icon)}",
                    "$s.Description = 'VidaPilot - Safe AI PC & Browser Control'",
                    "$s.Save()",
                ]
            )
        ps_script = "; ".join(lines)
        res = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_script],
            capture_output=True,
            text=True,
            creationflags=0x08000000,
        )
        if res.returncode != 0:
            err = (res.stderr or res.stdout or "").strip()
            return False, f"Failed to create shortcuts: {err}"
        created = ", ".join(str(p) for p in paths)
        return True, f"Shortcuts ready: {created}"
    except Exception as exc:
        return False, f"Failed to create shortcuts: {exc}"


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
