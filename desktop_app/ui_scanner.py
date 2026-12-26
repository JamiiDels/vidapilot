"""Fast, zero-screenshot Windows UI Automation + Win32 fallback scanner.

Keeps a single warm hidden PowerShell worker alive (compiling UIAutomationClient
and Win32 helpers once) so repeat scans run in ~40-100ms instead of ~1.1s, and
applies spatial bounding-box deduplication so the same control is never returned
twice across UIA and Win32 fallback passes.
"""

from __future__ import annotations

import atexit
import json
import queue
import subprocess
import sys
import threading
from typing import Any, Dict, List, Optional, Tuple


_WORKER_PS_SCRIPT = r"""
$ErrorActionPreference = "SilentlyContinue"
[Console]::InputEncoding = [System.Text.Encoding]::UTF8
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
Add-Type @"
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Text;
public static class Win32UIScan {
    public delegate bool EnumProc(IntPtr hWnd, IntPtr lParam);
    [StructLayout(LayoutKind.Sequential)] public struct RECT { public int L, T, R, B; }
    [DllImport("shcore.dll")] public static extern int SetProcessDpiAwareness(int value);
    [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint pid);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetWindowText(IntPtr hWnd, StringBuilder sb, int max);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetClassName(IntPtr hWnd, StringBuilder sb, int max);
    [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr hWnd, out RECT rect);
    [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool IsWindowEnabled(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool EnumChildWindows(IntPtr hParent, EnumProc cb, IntPtr lParam);

    public static void EnableDpi() {
        try { SetProcessDpiAwareness(2); } catch { try { SetProcessDPIAware(); } catch {} }
    }

    public static List<string[]> GetVisibleChildren(IntPtr parent) {
        var list = new List<string[]>();
        EnumChildWindows(parent, delegate(IntPtr h, IntPtr lp) {
            if (!IsWindowVisible(h)) return true;
            RECT r;
            if (!GetWindowRect(h, out r)) return true;
            int w = r.R - r.L;
            int hh = r.B - r.T;
            if (w < 4 || hh < 4) return true;
            var cls = new StringBuilder(128);
            GetClassName(h, cls, 128);
            var txt = new StringBuilder(256);
            GetWindowText(h, txt, 256);
            bool en = IsWindowEnabled(h);
            list.Add(new string[] {
                cls.ToString(),
                txt.ToString(),
                r.L.ToString(),
                r.T.ToString(),
                r.R.ToString(),
                r.B.ToString(),
                en ? "1" : "0"
            });
            return true;
        }, IntPtr.Zero);
        return list;
    }
}
"@

[Win32UIScan]::EnableDpi()

$script:UiaTypes = @(
    [System.Windows.Automation.ControlType]::Button,
    [System.Windows.Automation.ControlType]::Edit,
    [System.Windows.Automation.ControlType]::Document,
    [System.Windows.Automation.ControlType]::ComboBox,
    [System.Windows.Automation.ControlType]::CheckBox,
    [System.Windows.Automation.ControlType]::RadioButton,
    [System.Windows.Automation.ControlType]::TabItem,
    [System.Windows.Automation.ControlType]::MenuItem,
    [System.Windows.Automation.ControlType]::ListItem,
    [System.Windows.Automation.ControlType]::TreeItem,
    [System.Windows.Automation.ControlType]::Hyperlink,
    [System.Windows.Automation.ControlType]::Slider,
    [System.Windows.Automation.ControlType]::SplitButton,
    [System.Windows.Automation.ControlType]::DataItem,
    [System.Windows.Automation.ControlType]::Spinner
)
$condList = New-Object System.Collections.Generic.List[System.Windows.Automation.Condition]
foreach ($t in $script:UiaTypes) {
    $condList.Add((New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty, $t)))
}
$script:UiaOrCond = New-Object System.Windows.Automation.OrCondition($condList.ToArray())

function Infer-Role([string]$clsName, [string]$fallbackRole) {
    $low = $clsName.ToLowerInvariant()
    if ($low -eq "button" -or $low.Contains("button")) { return "Button" }
    if ($low -eq "edit" -or $low.Contains("richedit") -or $low.Contains("entry")) { return "Edit" }
    if ($low.Contains("combobox")) { return "ComboBox" }
    if ($low.Contains("listbox") -or $low.Contains("syslistview")) { return "ListItem" }
    if ($low.Contains("treeview")) { return "TreeItem" }
    if ($low.Contains("systabcontrol")) { return "TabItem" }
    if ($low.Contains("trackbar") -or $low.Contains("slider")) { return "Slider" }
    if ($fallbackRole -and $fallbackRole -ne "Pane") { return $fallbackRole }
    return "Control"
}

function Run-Scan([int]$ScreenW, [int]$ScreenH, [int]$MaxElements, [string]$FilterText, [int64]$TargetHwnd) {
    $hwnd = if ($TargetHwnd -gt 0) { [IntPtr]$TargetHwnd } else { [Win32UIScan]::GetForegroundWindow() }
    if ($hwnd -eq [IntPtr]::Zero) {
        return '{"ok":false,"error":"No foreground window found."}'
    }

    $sb = New-Object System.Text.StringBuilder 512
    [void][Win32UIScan]::GetWindowText($hwnd, $sb, 512)
    $winTitle = $sb.ToString()

    $pidOut = [uint32]0
    [void][Win32UIScan]::GetWindowThreadProcessId($hwnd, [ref]$pidOut)
    $procName = ""
    try { $procName = (Get-Process -Id $pidOut -ErrorAction Stop).ProcessName } catch {}

    $maxX = [Math]::Max(1, $ScreenW - 1)
    $maxY = [Math]::Max(1, $ScreenH - 1)
    $normX = { param([double]$x) [Math]::Max(0, [Math]::Min(1000, [int][Math]::Round(($x / $maxX) * 1000.0))) }
    $normY = { param([double]$y) [Math]::Max(0, [Math]::Min(1000, [int][Math]::Round(($y / $maxY) * 1000.0))) }

    $winRect = New-Object Win32UIScan+RECT
    $hasWinRect = [Win32UIScan]::GetWindowRect($hwnd, [ref]$winRect)
    $winArea = 0.0
    $winBoxNorm = $null
    if ($hasWinRect) {
        $ww = [double]($winRect.R - $winRect.L)
        $wh = [double]($winRect.B - $winRect.T)
        if ($ww -gt 0 -and $wh -gt 0) {
            $winArea = $ww * $wh
            $winBoxNorm = @((& $normX $winRect.L), (& $normY $winRect.T), (& $normX $winRect.R), (& $normY $winRect.B))
        }
    }

    $filterLow = $FilterText.Trim().ToLowerInvariant()
    $rawCap = [Math]::Min(240, [Math]::Max(20, $MaxElements * 2))
    $items = New-Object System.Collections.Generic.List[object]

    $addItem = {
        param([string]$role, [string]$name, [string]$clsName, [double]$left, [double]$top, [double]$right, [double]$bottom, [bool]$enabled, [string]$val)
        if ($items.Count -ge $rawCap) { return }
        $w = $right - $left
        $h = $bottom - $top
        if ($w -lt 4 -or $h -lt 4) { return }
        $cx = $left + ($w / 2.0)
        $cy = $top + ($h / 2.0)
        if ($cx -lt 0 -or $cy -lt 0 -or $cx -gt $ScreenW -or $cy -gt $ScreenH) { return }
        if ($filterLow.Length -gt 0) {
            $hay = ($name + " " + $role + " " + $clsName + " " + $val).ToLowerInvariant()
            if (-not $hay.Contains($filterLow)) { return }
        }
        if ($name.Length -gt 80) { $name = $name.Substring(0, 80) }
        $entry = [ordered]@{
            role = $role
            name = $name
            norm_x = (& $normX $cx)
            norm_y = (& $normY $cy)
            box_norm = @((& $normX $left), (& $normY $top), (& $normX $right), (& $normY $bottom))
            enabled = $enabled
        }
        if ($clsName.Length -gt 0 -and $clsName -ne $role) { $entry.class_name = $clsName }
        if ($val.Length -gt 0 -and $val -ne $name) { $entry.value = $val }
        $items.Add($entry)
    }

    $root = [System.Windows.Automation.AutomationElement]::FromHandle($hwnd)
    $scanMode = "uia"

    # Pass 1: Standard rich UIA interactive controls
    if ($null -ne $root) {
        $all = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, $script:UiaOrCond)
        foreach ($el in $all) {
            if ($items.Count -ge $rawCap) { break }
            try {
                $cur = $el.Current
                if ($cur.IsOffscreen) { continue }
                $rect = $cur.BoundingRectangle
                if ([double]::IsInfinity($rect.Width) -or [double]::IsNaN($rect.Width)) { continue }
                if ($rect.Width -lt 4 -or $rect.Height -lt 4) { continue }
                $role = $cur.ControlType.ProgrammaticName -replace '^ControlType\.', ''
                $name = [string]$cur.Name
                if ($null -eq $name) { $name = "" }
                $name = ($name -replace '\s+', ' ').Trim()
                $val = ""
                try {
                    $vp = $null
                    if ($el.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern, [ref]$vp)) {
                        $rawVal = [string]$vp.Current.Value
                        if ($rawVal) {
                            $rawVal = ($rawVal -replace '\s+', ' ').Trim()
                            if ($rawVal.Length -gt 80) { $rawVal = $rawVal.Substring(0, 80) }
                            $val = $rawVal
                        }
                    }
                } catch {}
                & $addItem $role $name "" $rect.X $rect.Y ($rect.X + $rect.Width) ($rect.Y + $rect.Height) ([bool]$cur.IsEnabled) $val
            } catch {}
        }
    }

    # Pass 2: Fallback for Tkinter / classic Win32 / custom controls
    if ($items.Count -lt 3) {
        $fallbackCandidates = New-Object System.Collections.Generic.List[object]
        if ($null -ne $root) {
            try {
                $allTrue = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
                foreach ($el in $allTrue) {
                    try {
                        $cur = $el.Current
                        if ($cur.IsOffscreen) { continue }
                        $rect = $cur.BoundingRectangle
                        if ([double]::IsInfinity($rect.Width) -or [double]::IsNaN($rect.Width)) { continue }
                        if ($rect.Width -lt 4 -or $rect.Height -lt 4) { continue }
                        $rawRole = $cur.ControlType.ProgrammaticName -replace '^ControlType\.', ''
                        $cls = [string]$cur.ClassName
                        if ($null -eq $cls) { $cls = "" }
                        $name = [string]$cur.Name
                        if ($null -eq $name) { $name = "" }
                        $name = ($name -replace '\s+', ' ').Trim()
                        $fallbackCandidates.Add([PSCustomObject]@{
                            role = (Infer-Role $cls $rawRole)
                            name = $name
                            cls = $cls
                            l = $rect.X; t = $rect.Y
                            r = ($rect.X + $rect.Width); b = ($rect.Y + $rect.Height)
                            area = ($rect.Width * $rect.Height)
                            en = [bool]$cur.IsEnabled
                        })
                    } catch {}
                }
            } catch {}
        }

        try {
            $kids = [Win32UIScan]::GetVisibleChildren($hwnd)
            foreach ($k in $kids) {
                $cls = [string]$k[0]
                $txt = ([string]$k[1] -replace '\s+', ' ').Trim()
                $l = [double]$k[2]; $t = [double]$k[3]; $r = [double]$k[4]; $b = [double]$k[5]
                $en = ($k[6] -eq "1")
                $fallbackCandidates.Add([PSCustomObject]@{
                    role = (Infer-Role $cls "Control")
                    name = $txt
                    cls = $cls
                    l = $l; t = $t; r = $r; b = $b
                    area = (($r - $l) * ($b - $t))
                    en = $en
                })
            }
        } catch {}

        $hasSmaller = $false
        foreach ($fc in $fallbackCandidates) {
            if ($winArea -le 0 -or $fc.area -lt ($winArea * 0.85)) {
                $hasSmaller = $true
                break
            }
        }
        $beforeCount = $items.Count
        foreach ($fc in $fallbackCandidates) {
            if ($items.Count -ge $rawCap) { break }
            if ($hasSmaller -and $winArea -gt 0 -and $fc.area -ge ($winArea * 0.85)) { continue }
            & $addItem $fc.role $fc.name $fc.cls $fc.l $fc.t $fc.r $fc.b $fc.en ""
        }
        if ($items.Count -gt $beforeCount) {
            $scanMode = "uia+win32_fallback"
        }
    }

    $out = [ordered]@{
        ok = $true
        window_title = $winTitle
        process_name = $procName
        scan_mode = $scanMode
        count = $items.Count
        elements = $items
    }
    if ($null -ne $winBoxNorm) {
        $out.window_box_norm = $winBoxNorm
    }
    return ($out | ConvertTo-Json -Depth 4 -Compress)
}

[Console]::Out.WriteLine('{"ready":true}')
[Console]::Out.Flush()

while ($true) {
    $line = [Console]::In.ReadLine()
    if ($null -eq $line) { break }
    $line = $line.Trim()
    if ($line.Length -eq 0) { continue }
    if ($line -eq "__EXIT__") { break }
    try {
        $req = $line | ConvertFrom-Json
        $sw = [int]$req.w
        $sh = [int]$req.h
        $me = [int]$req.m
        $ft = if ($null -ne $req.f) { [string]$req.f } else { "" }
        $th = if ($null -ne $req.hwnd) { [int64]$req.hwnd } else { [int64]0 }
        $resp = Run-Scan $sw $sh $me $ft $th
    } catch {
        $msg = ($_.Exception.Message -replace '\s+', ' ').Trim()
        $resp = (@{ ok = $false; error = $msg } | ConvertTo-Json -Compress)
    }
    [Console]::Out.WriteLine($resp)
    [Console]::Out.Flush()
}
"""

_GENERIC_ROLES = {"control", "pane", "custom", ""}


def _richness_score(el: dict) -> int:
    role = str(el.get("role") or "").strip().lower()
    score = 0
    if role not in _GENERIC_ROLES:
        score += 4
    if str(el.get("name") or "").strip():
        score += 3
    if str(el.get("value") or "").strip():
        score += 2
    if el.get("enabled"):
        score += 1
    return score


def _box_iou(a: List[int], b: List[int]) -> float:
    ix1 = max(a[0], b[0])
    iy1 = max(a[1], b[1])
    ix2 = min(a[2], b[2])
    iy2 = min(a[3], b[3])
    if ix2 <= ix1 or iy2 <= iy1:
        return 0.0
    inter = float((ix2 - ix1) * (iy2 - iy1))
    area_a = max(1.0, float((a[2] - a[0]) * (a[3] - a[1])))
    area_b = max(1.0, float((b[2] - b[0]) * (b[3] - b[1])))
    return inter / (area_a + area_b - inter)


def _is_duplicate(a: dict, b: dict) -> bool:
    if abs(int(a.get("norm_x", 0)) - int(b.get("norm_x", 0))) > 6:
        return False
    if abs(int(a.get("norm_y", 0)) - int(b.get("norm_y", 0))) > 6:
        return False
    ba = a.get("box_norm")
    bb = b.get("box_norm")
    if isinstance(ba, list) and len(ba) == 4 and isinstance(bb, list) and len(bb) == 4:
        if _box_iou(ba, bb) >= 0.55:
            return True
        wa, ha = abs(ba[2] - ba[0]), abs(ba[3] - ba[1])
        wb, hb = abs(bb[2] - bb[0]), abs(bb[3] - bb[1])
        if abs(wa - wb) <= 15 and abs(ha - hb) <= 15:
            return True
        return False
    return True


def _dedupe_elements(elements: List[dict], max_elements: int) -> List[dict]:
    kept: List[dict] = []
    for cand in elements:
        if not isinstance(cand, dict):
            continue
        merged = False
        for i, existing in enumerate(kept):
            if _is_duplicate(existing, cand):
                if _richness_score(cand) > _richness_score(existing):
                    winner = dict(cand)
                    loser = existing
                else:
                    winner = dict(existing)
                    loser = cand
                if not str(winner.get("name") or "").strip() and str(loser.get("name") or "").strip():
                    winner["name"] = loser["name"]
                if not str(winner.get("value") or "").strip() and str(loser.get("value") or "").strip():
                    winner["value"] = loser["value"]
                kept[i] = winner
                merged = True
                break
        if not merged:
            kept.append(dict(cand))

    # Drop generic unnamed wrapper containers (e.g. Tkinter outer TkChild frame)
    # that strictly enclose 2+ smaller controls regardless of titlebar height.
    def _contains(outer: List[int], inner: List[int]) -> bool:
        return (
            outer[0] <= inner[0]
            and outer[1] <= inner[1]
            and outer[2] >= inner[2]
            and outer[3] >= inner[3]
            and (outer[2] - outer[0]) * (outer[3] - outer[1]) > (inner[2] - inner[0]) * (inner[3] - inner[1])
        )

    filtered: List[dict] = []
    for i, item in enumerate(kept):
        role_low = str(item.get("role") or "").strip().lower()
        name_txt = str(item.get("name") or "").strip()
        val_txt = str(item.get("value") or "").strip()
        box = item.get("box_norm")
        if role_low in _GENERIC_ROLES and not name_txt and not val_txt and isinstance(box, list) and len(box) == 4:
            enclosed = 0
            for j, other in enumerate(kept):
                if i == j:
                    continue
                ob = other.get("box_norm")
                if isinstance(ob, list) and len(ob) == 4 and _contains(box, ob):
                    enclosed += 1
                    if enclosed >= 2:
                        break
            if enclosed >= 2:
                continue
        filtered.append(item)

    result: List[dict] = []
    for idx, item in enumerate(filtered[:max_elements], start=1):
        entry: Dict[str, Any] = {
            "id": idx,
            "role": item.get("role", "Control"),
            "name": item.get("name", ""),
            "norm_x": item.get("norm_x", 0),
            "norm_y": item.get("norm_y", 0),
        }
        if "box_norm" in item:
            entry["box_norm"] = item["box_norm"]
        entry["enabled"] = bool(item.get("enabled", True))
        if item.get("class_name"):
            entry["class_name"] = item["class_name"]
        if item.get("value"):
            entry["value"] = item["value"]
        result.append(entry)
    return result


class _UIAWorker:
    """Thread-safe persistent PowerShell UIA worker."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._proc: Optional[subprocess.Popen[str]] = None
        self._out_q: queue.Queue[Optional[str]] = queue.Queue()
        self._reader: Optional[threading.Thread] = None

    def _start_locked(self) -> bool:
        if self._proc is not None and self._proc.poll() is None:
            return True
        self._stop_locked()
        self._out_q = queue.Queue()
        try:
            proc = subprocess.Popen(
                [
                    "powershell",
                    "-NoProfile",
                    "-NonInteractive",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-Command",
                    _WORKER_PS_SCRIPT,
                ],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=0x08000000,
            )
        except Exception:
            return False

        def _reader_loop(p: subprocess.Popen[str], q: queue.Queue[Optional[str]]) -> None:
            assert p.stdout is not None
            try:
                for line in p.stdout:
                    q.put(line)
            except Exception:
                pass
            finally:
                q.put(None)

        t = threading.Thread(target=_reader_loop, args=(proc, self._out_q), name="UIAWorkerReader", daemon=True)
        t.start()
        self._proc = proc
        self._reader = t

        try:
            ready_line = self._out_q.get(timeout=8.0)
        except queue.Empty:
            self._stop_locked()
            return False
        if not ready_line or '"ready":true' not in ready_line:
            self._stop_locked()
            return False
        return True

    def _stop_locked(self) -> None:
        proc = self._proc
        self._proc = None
        self._reader = None
        if proc is None:
            return
        try:
            if proc.stdin and proc.poll() is None:
                proc.stdin.write("__EXIT__\n")
                proc.stdin.flush()
        except Exception:
            pass
        try:
            proc.terminate()
            proc.wait(timeout=1.0)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass

    def stop(self) -> None:
        with self._lock:
            self._stop_locked()

    def prewarm(self) -> bool:
        with self._lock:
            return self._start_locked()

    def scan(self, req: dict, timeout_s: float = 5.0) -> dict:
        with self._lock:
            if not self._start_locked():
                return {"ok": False, "error": "Failed to start UI Automation worker."}
            proc = self._proc
            if proc is None or proc.stdin is None:
                return {"ok": False, "error": "UI Automation worker stdin unavailable."}
            try:
                proc.stdin.write(json.dumps(req, ensure_ascii=False) + "\n")
                proc.stdin.flush()
            except Exception as exc:
                self._stop_locked()
                return {"ok": False, "error": f"UI Automation worker write failed: {exc}"}

            try:
                raw = self._out_q.get(timeout=timeout_s)
            except queue.Empty:
                self._stop_locked()
                return {"ok": False, "error": f"UI Automation scan timed out (>{timeout_s:.0f}s)."}

            if raw is None:
                self._stop_locked()
                return {"ok": False, "error": "UI Automation worker exited unexpectedly."}

            raw = raw.strip()
            if not raw:
                return {"ok": False, "error": "Empty output from UI Automation worker."}
            try:
                data = json.loads(raw)
                if isinstance(data, dict):
                    return data
            except Exception:
                pass
            return {"ok": False, "error": f"Invalid UI scan output: {raw[:200]}"}


_WORKER = _UIAWorker()
atexit.register(_WORKER.stop)


def prewarm_ui_scanner() -> None:
    """Start the hidden UIA PowerShell worker in the background for fast first scan."""
    if sys.platform != "win32":
        return
    threading.Thread(target=_WORKER.prewarm, name="UIAPrewarm", daemon=True).start()


def scan_foreground_window(
    screen_size: Tuple[int, int],
    max_elements: int = 60,
    filter_text: str = "",
    hwnd: int = 0,
) -> dict:
    """Inspect interactive controls in the foreground (or target HWND) Windows app without a screenshot."""
    if sys.platform != "win32":
        return {"ok": False, "error": "scan_desktop_ui is only available on Windows."}

    sw, sh = max(1, int(screen_size[0])), max(1, int(screen_size[1]))
    cap = max(1, min(120, int(max_elements or 60)))
    req = {
        "w": sw,
        "h": sh,
        "m": cap,
        "f": str(filter_text or "").strip(),
        "hwnd": max(0, int(hwnd or 0)),
    }
    res = _WORKER.scan(req, timeout_s=5.0)
    if res.get("ok") and isinstance(res.get("elements"), list):
        deduped = _dedupe_elements(res["elements"], cap)
        res["elements"] = deduped
        res["count"] = len(deduped)
    return res
