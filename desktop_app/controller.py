"""DPI-aware Win32 mouse/keyboard controller & crosshair screen capture.

Uses only Python stdlib (ctypes) + Pillow (PIL).
All AI coordinates use a normalized 0..1000 grid to avoid DPI scaling drift.
"""

from __future__ import annotations

import base64
import ctypes
from ctypes import wintypes
import io
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from PIL import Image, ImageDraw, ImageFont, ImageGrab

# ----------------------------------------------------------------------
# Per-Monitor DPI Awareness (must execute before querying screen metrics)
# ----------------------------------------------------------------------
def _enable_dpi_awareness() -> None:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # Per-monitor v2 / aware
        return
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


_enable_dpi_awareness()

# ----------------------------------------------------------------------
# 64-bit safe Win32 SendInput structures
# ----------------------------------------------------------------------
INPUT_MOUSE = 0
INPUT_KEYBOARD = 1
INPUT_HARDWARE = 2

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_ABSOLUTE = 0x8000

KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

WHEEL_DELTA = 120

ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", MOUSEINPUT),
        ("ki", KEYBDINPUT),
        ("hi", HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    _anonymous_ = ("_union",)
    _fields_ = [
        ("type", wintypes.DWORD),
        ("_union", _INPUT_UNION),
    ]


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


VK_MAP: Dict[str, int] = {
    "backspace": 0x08,
    "tab": 0x09,
    "enter": 0x0D,
    "return": 0x0D,
    "shift": 0x10,
    "ctrl": 0x11,
    "control": 0x11,
    "alt": 0x12,
    "menu": 0x12,
    "pause": 0x13,
    "capslock": 0x14,
    "esc": 0x1B,
    "escape": 0x1B,
    "space": 0x20,
    "pageup": 0x21,
    "pagedown": 0x22,
    "end": 0x23,
    "home": 0x24,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "insert": 0x2D,
    "delete": 0x2E,
    "del": 0x2E,
    "win": 0x5B,
    "lwin": 0x5B,
    "meta": 0x5B,
    "super": 0x5B,
}
# Digits 0-9
for _d in range(10):
    VK_MAP[str(_d)] = 0x30 + _d
# Letters a-z
for _i in range(26):
    VK_MAP[chr(ord("a") + _i)] = 0x41 + _i
# F1-F11 (F12 is reserved for hardware emergency stop!)
for _f in range(1, 12):
    VK_MAP[f"f{_f}"] = 0x6F + _f


def _send_inputs(inputs: List[INPUT]) -> int:
    arr = (INPUT * len(inputs))(*inputs)
    user32 = ctypes.windll.user32
    return int(user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT)))


def _load_font(size: int) -> ImageFont.ImageFont:
    for name in ("consola.ttf", "segoeui.ttf", "arial.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except Exception:
            continue
    return ImageFont.load_default()


class PCController:
    """Normalized-coordinate Win32 controller & crosshair screenshot engine."""

    def __init__(
        self,
        is_armed_fn: Optional[Callable[[], bool]] = None,
        on_click_ripple: Optional[Callable[[int, int], None]] = None,
    ) -> None:
        self._is_armed_fn = is_armed_fn or (lambda: True)
        self._on_click_ripple = on_click_ripple
        self.last_action_point: Optional[Dict[str, Any]] = None
        self.last_preview_image: Optional[Image.Image] = None
        self.last_screenshot_data_url: Optional[str] = None
        self._last_capture_thumb: Optional[bytes] = None
        self._font_sm = _load_font(13)
        self._font_md = _load_font(15)

    def get_screen_size(self) -> Tuple[int, int]:
        try:
            user32 = ctypes.windll.user32
            w = int(user32.GetSystemMetrics(0))
            h = int(user32.GetSystemMetrics(1))
            if w > 0 and h > 0:
                return w, h
        except Exception:
            pass
        img = ImageGrab.grab()
        return img.size

    def get_cursor_pos(self) -> Tuple[int, int]:
        try:
            pt = _POINT()
            if ctypes.windll.user32.GetCursorPos(ctypes.byref(pt)):
                return int(pt.x), int(pt.y)
        except Exception:
            pass
        return 0, 0

    def norm_to_pixel(self, norm_x: float, norm_y: float, clamp_corner_guard: bool = True) -> Tuple[int, int]:
        """Convert normalized (0..1000, 0..1000) coordinates to physical pixels."""
        w, h = self.get_screen_size()
        nx = max(0.0, min(1000.0, float(norm_x)))
        ny = max(0.0, min(1000.0, float(norm_y)))
        px = int(round((nx / 1000.0) * max(1, w - 1)))
        py = int(round((ny / 1000.0) * max(1, h - 1)))
        # Prevent accidental triggering of the (<=5, <=5) top-left corner panic slam
        if clamp_corner_guard and px < 8 and py < 8:
            px = max(px, 8)
            py = max(py, 8)
        return px, py

    def pixel_to_norm(self, px: int, py: int) -> Tuple[int, int]:
        w, h = self.get_screen_size()
        nx = int(round((px / max(1, w - 1)) * 1000.0))
        ny = int(round((py / max(1, h - 1)) * 1000.0))
        return max(0, min(1000, nx)), max(0, min(1000, ny))

    # ------------------------------------------------------------------
    # Fast low-res frame diff helper (used for if_changed & action feedback)
    # ------------------------------------------------------------------
    def grab_diff_thumb(self) -> Optional[bytes]:
        try:
            img = ImageGrab.grab().convert("L").resize((64, 36), Image.Resampling.BILINEAR)
            return img.tobytes()
        except Exception:
            return None

    @staticmethod
    def compute_diff_pct(before: Optional[bytes], after: Optional[bytes], threshold: int = 8) -> Optional[float]:
        if not before or not after or len(before) != len(after):
            return None
        diff = sum(1 for a, b in zip(before, after) if abs(a - b) > threshold)
        return round((diff / float(len(before))) * 100.0, 1)

    # ------------------------------------------------------------------
    # Screen capture with Last-Click Crosshair & 0..1000 ruler ticks
    # ------------------------------------------------------------------
    def capture_screen(
        self,
        draw_grid: bool = True,
        max_width: int = 1280,
        jpeg_quality: int = 72,
        region: Optional[List[float]] = None,
        if_changed: bool = False,
    ) -> dict:
        img = ImageGrab.grab().convert("RGB")
        full_w, full_h = img.size
        cx, cy = self.get_cursor_pos()
        cur_nx, cur_ny = self.pixel_to_norm(cx, cy)

        # Compute raw thumbnail BEFORE stamping grid/crosshair so diff stays accurate
        raw_thumb = img.convert("L").resize((64, 36), Image.Resampling.BILINEAR).tobytes()
        valid_region: Optional[List[float]] = None
        if isinstance(region, (list, tuple)) and len(region) == 4:
            try:
                rx1, ry1, rx2, ry2 = [max(0.0, min(1000.0, float(v))) for v in region]
                if rx2 > rx1 and ry2 > ry1:
                    valid_region = [round(rx1, 1), round(ry1, 1), round(rx2, 1), round(ry2, 1)]
            except Exception:
                valid_region = None

        diff_pct: Optional[float] = None
        if if_changed and valid_region is None and self._last_capture_thumb is not None:
            diff_pct = self.compute_diff_pct(self._last_capture_thumb, raw_thumb)
            if diff_pct is not None and diff_pct < 0.4:
                return {
                    "ok": True,
                    "unchanged": True,
                    "screen_changed_pct": diff_pct,
                    "screen_size": [full_w, full_h],
                    "cursor_norm": [cur_nx, cur_ny],
                    "last_action_point": dict(self.last_action_point) if self.last_action_point else None,
                }

        if valid_region is None:
            self._last_capture_thumb = raw_thumb

        draw = ImageDraw.Draw(img, "RGBA")

        # 1. Normalized 0..1000 border ruler ticks
        if draw_grid:
            # Subtle header/left strips so labels stay legible on any wallpaper
            draw.rectangle([0, 0, full_w, 22], fill=(10, 14, 24, 155))
            draw.rectangle([0, 0, 40, full_h], fill=(10, 14, 24, 155))
            for val in range(100, 1000, 100):
                gx = int(round((val / 1000.0) * (full_w - 1)))
                gy = int(round((val / 1000.0) * (full_h - 1)))
                # Top ticks
                draw.line([(gx, 0), (gx, 10)], fill=(56, 189, 248, 220), width=2)
                draw.line([(gx, 22), (gx, full_h)], fill=(56, 189, 248, 28), width=1)
                draw.text((gx + 3, 3), str(val), fill=(226, 232, 240, 230), font=self._font_sm)
                # Left ticks
                draw.line([(0, gy), (10, gy)], fill=(56, 189, 248, 220), width=2)
                draw.line([(40, gy), (full_w, gy)], fill=(56, 189, 248, 28), width=1)
                draw.text((4, gy + 2), str(val), fill=(226, 232, 240, 230), font=self._font_sm)

        # 2. Current cursor marker (cyan diamond)
        if 0 <= cx < full_w and 0 <= cy < full_h:
            r = 8
            draw.polygon(
                [(cx, cy - r), (cx + r, cy), (cx, cy + r), (cx - r, cy)],
                fill=(34, 211, 238, 120),
                outline=(255, 255, 255, 235),
            )

        # 3. Last-Click Crosshair Bullseye stamp
        if self.last_action_point:
            lx = int(self.last_action_point["px"])
            ly = int(self.last_action_point["py"])
            lnx = int(self.last_action_point["norm_x"])
            lny = int(self.last_action_point["norm_y"])
            tag = str(self.last_action_point.get("label", "LAST CLICK")).upper()

            if 0 <= lx < full_w and 0 <= ly < full_h:
                # Outer dark halo for contrast
                draw.ellipse([lx - 24, ly - 24, lx + 24, ly + 24], outline=(0, 0, 0, 200), width=5)
                # Outer bright red ring
                draw.ellipse([lx - 22, ly - 22, lx + 22, ly + 22], outline=(255, 45, 85, 255), width=3)
                # Inner ring
                draw.ellipse([lx - 8, ly - 8, lx + 8, ly + 8], outline=(255, 255, 255, 255), width=3)
                draw.ellipse([lx - 5, ly - 5, lx + 5, ly + 5], fill=(255, 45, 85, 230))
                # Perpendicular crosshair lines
                draw.line([(lx - 32, ly), (lx - 11, ly)], fill=(255, 45, 85, 255), width=3)
                draw.line([(lx + 11, ly), (lx + 32, ly)], fill=(255, 45, 85, 255), width=3)
                draw.line([(lx, ly - 32), (lx, ly - 11)], fill=(255, 45, 85, 255), width=3)
                draw.line([(lx, ly + 11), (lx, ly + 32)], fill=(255, 45, 85, 255), width=3)

                label = f"{tag} ({lnx}, {lny})"
                tx = lx + 28 if lx + 210 < full_w else max(45, lx - 195)
                ty = ly - 34 if ly - 40 > 24 else min(full_h - 32, ly + 26)
                draw.rounded_rectangle([tx - 6, ty - 3, tx + 178, ty + 20], radius=5, fill=(15, 23, 42, 230), outline=(255, 45, 85, 240), width=2)
                draw.text((tx, ty), label, fill=(255, 255, 255, 255), font=self._font_sm)

        # Optional region crop (normalized 0..1000)
        if valid_region is not None:
            px1 = int(round((valid_region[0] / 1000.0) * full_w))
            py1 = int(round((valid_region[1] / 1000.0) * full_h))
            px2 = int(round((valid_region[2] / 1000.0) * full_w))
            py2 = int(round((valid_region[3] / 1000.0) * full_h))
            px2 = max(px1 + 1, min(full_w, px2))
            py2 = max(py1 + 1, min(full_h, py2))
            img = img.crop((px1, py1, px2, py2))

        # Resize proportionally for AI token efficiency
        cur_w, cur_h = img.size
        if cur_w > max_width:
            ratio = max_width / float(cur_w)
            resized = img.resize((max_width, max(1, int(round(cur_h * ratio)))), Image.Resampling.LANCZOS)
        else:
            resized = img

        buf = io.BytesIO()
        q = max(35, min(95, int(jpeg_quality)))
        resized.save(buf, format="JPEG", quality=q, optimize=True)
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        data_url = f"data:image/jpeg;base64,{b64}"

        if valid_region is None:
            self.last_preview_image = resized.copy()
            self.last_screenshot_data_url = data_url

        out = {
            "ok": True,
            "screen_size": [full_w, full_h],
            "image_size": list(resized.size),
            "cursor_norm": [cur_nx, cur_ny],
            "last_action_point": dict(self.last_action_point) if self.last_action_point else None,
            "image_b64": b64,
            "image_data_url": data_url,
            "mime_type": "image/jpeg",
        }
        if valid_region is not None:
            out["region"] = valid_region
        if diff_pct is not None:
            out["screen_changed_pct"] = diff_pct
        return out

    # ------------------------------------------------------------------
    # Mouse Actions
    # ------------------------------------------------------------------
    def _smooth_move_to(self, target_px: int, target_py: int, steps: int = 8, duration_s: float = 0.12) -> bool:
        user32 = ctypes.windll.user32
        sx, sy = self.get_cursor_pos()
        step_sleep = duration_s / max(1, steps)
        for i in range(1, steps + 1):
            if not self._is_armed_fn():
                return False
            t = i / float(steps)
            ix = int(round(sx + (target_px - sx) * t))
            iy = int(round(sy + (target_py - sy) * t))
            user32.SetCursorPos(ix, iy)
            time.sleep(step_sleep)
        return True

    def mouse_move(self, norm_x: float, norm_y: float, dry_run: bool = False) -> dict:
        px, py = self.norm_to_pixel(norm_x, norm_y)
        nx, ny = int(round(max(0.0, min(1000.0, float(norm_x))))), int(round(max(0.0, min(1000.0, float(norm_y)))))
        self.last_action_point = {"px": px, "py": py, "norm_x": nx, "norm_y": ny, "label": "LAST MOVE"}
        if dry_run:
            return {"ok": True, "dry_run": True, "norm": [nx, ny], "pixel": [px, py]}
        completed = self._smooth_move_to(px, py)
        return {"ok": completed, "dry_run": False, "norm": [nx, ny], "pixel": [px, py], "aborted": not completed}

    def mouse_click(
        self,
        norm_x: float,
        norm_y: float,
        button: str = "left",
        double: bool = False,
        dry_run: bool = False,
    ) -> dict:
        btn = button.lower().strip()
        if btn not in {"left", "right", "middle"}:
            return {"ok": False, "error": f"Unsupported button: {button}"}

        px, py = self.norm_to_pixel(norm_x, norm_y)
        nx, ny = int(round(max(0.0, min(1000.0, float(norm_x))))), int(round(max(0.0, min(1000.0, float(norm_y)))))
        self.last_action_point = {"px": px, "py": py, "norm_x": nx, "norm_y": ny, "label": "LAST CLICK"}

        if dry_run:
            return {
                "ok": True,
                "dry_run": True,
                "button": btn,
                "double": bool(double),
                "norm": [nx, ny],
                "pixel": [px, py],
            }

        completed = self._smooth_move_to(px, py)
        if not completed:
            return {"ok": False, "error": "Aborted mid-move because controller was disarmed"}

        flags_map = {
            "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
            "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
            "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
        }
        down_flag, up_flag = flags_map[btn]

        if self._on_click_ripple:
            try:
                self._on_click_ripple(px, py)
            except Exception:
                pass

        clicks = 2 if double else 1
        for i in range(clicks):
            down = INPUT(type=INPUT_MOUSE, mi=MOUSEINPUT(0, 0, 0, down_flag, 0, 0))
            up = INPUT(type=INPUT_MOUSE, mi=MOUSEINPUT(0, 0, 0, up_flag, 0, 0))
            _send_inputs([down, up])
            if i == 0 and clicks == 2:
                time.sleep(0.06)

        return {
            "ok": True,
            "dry_run": False,
            "button": btn,
            "double": bool(double),
            "norm": [nx, ny],
            "pixel": [px, py],
        }

    def mouse_scroll(
        self,
        clicks: int,
        norm_x: Optional[float] = None,
        norm_y: Optional[float] = None,
        dry_run: bool = False,
    ) -> dict:
        px, py = (
            self.norm_to_pixel(norm_x, norm_y)
            if norm_x is not None and norm_y is not None
            else self.get_cursor_pos()
        )
        delta = int(clicks) * WHEEL_DELTA
        if dry_run:
            return {"ok": True, "dry_run": True, "clicks": int(clicks), "wheel_delta": delta, "pixel": [px, py]}

        if norm_x is not None and norm_y is not None:
            if not self._smooth_move_to(px, py, steps=5, duration_s=0.08):
                return {"ok": False, "error": "Aborted because controller was disarmed"}

        ev = INPUT(type=INPUT_MOUSE, mi=MOUSEINPUT(0, 0, delta & 0xFFFFFFFF, MOUSEEVENTF_WHEEL, 0, 0))
        _send_inputs([ev])
        return {"ok": True, "dry_run": False, "clicks": int(clicks), "wheel_delta": delta, "pixel": [px, py]}

    # ------------------------------------------------------------------
    # Keyboard Actions
    # ------------------------------------------------------------------
    def keyboard_type(self, text: str, dry_run: bool = False) -> dict:
        if dry_run:
            return {"ok": True, "dry_run": True, "length": len(text), "preview": text[:60]}

        sent = 0
        for ch in text:
            if not self._is_armed_fn():
                return {"ok": False, "error": "Aborted typing because controller was disarmed", "sent": sent}
            if ch == "\n":
                self.keyboard_hotkey("enter", dry_run=False)
                sent += 1
                continue
            if ch == "\t":
                self.keyboard_hotkey("tab", dry_run=False)
                sent += 1
                continue
            code = ord(ch)
            # Use KEYEVENTF_UNICODE for literal characters (supports full BMP)
            down = INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(0, code, KEYEVENTF_UNICODE, 0, 0))
            up = INPUT(
                type=INPUT_KEYBOARD,
                ki=KEYBDINPUT(0, code, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, 0, 0),
            )
            _send_inputs([down, up])
            sent += 1
            time.sleep(0.008)
        return {"ok": True, "dry_run": False, "sent": sent}

    def keyboard_hotkey(self, hotkey: str, dry_run: bool = False) -> dict:
        parts = [p.strip().lower() for p in str(hotkey).split("+") if p.strip()]
        if not parts:
            return {"ok": False, "error": "Empty hotkey string"}

        vk_codes: List[int] = []
        for p in parts:
            if p == "f12":
                return {"ok": False, "error": "F12 is reserved for hardware emergency stop"}
            if p not in VK_MAP:
                return {"ok": False, "error": f"Unsupported key: {p}"}
            vk_codes.append(VK_MAP[p])

        if dry_run:
            return {"ok": True, "dry_run": True, "hotkey": "+".join(parts), "vk_codes": vk_codes}

        # Press down in order, release in reverse order
        inputs = [INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(vk, 0, 0, 0, 0)) for vk in vk_codes]
        inputs += [
            INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(vk, 0, KEYEVENTF_KEYUP, 0, 0))
            for vk in reversed(vk_codes)
        ]
        _send_inputs(inputs)
        return {"ok": True, "dry_run": False, "hotkey": "+".join(parts), "vk_codes": vk_codes}
