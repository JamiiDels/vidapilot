"""VidaPilot — Minimalist 3-tab Windows 11 Desktop Companion with crisp typography.

Typography scale (fixing Pillow px vs Tkinter pt scaling):
- Hero title: Segoe UI Semibold 11pt (~14.5px)
- Section headers: Segoe UI Semibold 10pt (~13.3px)
- Body & captions: Segoe UI 9pt (~12px) / 8pt (~10.6px)
- Monospace: Consolas 9pt (~12px) / 8pt (~10.6px)
- Supersampled 4x button labels: true 11px–13px Segoe UI Semibold
"""

from __future__ import annotations

import ctypes
import json
import shutil
import sys
import threading
import time
import tkinter as tk
import urllib.request
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox
from typing import Callable, Optional, Tuple

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageTk

from .controller import PCController
from .creator_config import (
    CUSTOM_TOOL_BRIEF_TEMPLATE,
    CUSTOM_TOOL_SUBJECT,
    LOCAL_SUPPORTERS,
    PRO_CHECKOUT_URL,
    SUPPORTERS_URL,
    TEAM_CHECKOUT_URL,
    WEBSITE_SUPPORTERS_URL,
    build_mailto_url,
    is_placeholder_email,
    is_placeholder_support_url,
    load_creator_links,
)
from .licensing import LicenseManager
from .paths import get_resource_dir, is_frozen
from .register_protocol import (
    check_uri_scheme,
    ensure_windows_shortcuts,
    register_uri_scheme,
)
from .safety import DEFAULT_AI_GUIDELINES, VISION_PRESETS, SafetyManager
from .server import BridgeServer


BG_OBSIDIAN = "#111114"
BG_CARD = "#16161b"
BG_CARD_ALT = "#111115"
HAIRLINE = "#1e1e26"
BORDER = "#26262f"
BORDER_SUBTLE = "#202028"
TEXT_MAIN = "#f4f4f5"
TEXT_MUTED = "#a1a1aa"
TEXT_DIM = "#7e7e8c"
ACCENT_YELLOW = "#facc15"
EMERALD = "#22c55e"
CRIMSON = "#dc2626"

FONT_TITLE = ("Segoe UI Semibold", 11)
FONT_SECTION = ("Segoe UI Semibold", 10)
FONT_BODY = ("Segoe UI", 9)
FONT_SUB = ("Segoe UI", 8)
FONT_MONO = ("Consolas", 9)
FONT_MONO_SM = ("Consolas", 8)

MATTE_BTN = (28, 28, 35)
MATTE_BTN_HOVER = (38, 38, 47)
MATTE_ELEVATED = (42, 42, 52)
MATTE_ELEVATED_HOVER = (54, 54, 66)
MATTE_BORDER = (46, 46, 56, 255)
MATTE_BORDER_HOVER = (66, 66, 80, 255)

MODE_SEGMENTS = [
    ("confirm_risky", "Smart", "Asks approval before risky commands or terminal actions."),
    ("confirm_all", "Ask All", "Asks your approval before every mouse or keyboard action."),
    ("observe_only", "View", "Screen viewing & page scanning only. Input disabled."),
    ("autonomous_safe", "Auto", "Runs actions freely while still blocking passwords & banking."),
]
MODE_DESC = {k: d for k, _lbl, d in MODE_SEGMENTS}

TIER_THEMES = {
    "free": {
        "title": "VidaPilot",
        "badge": "",
        "dwm_border": BORDER,
        "dwm_caption": "#9ca3af",
        "hero_idle": BORDER,
        "hero_armed": "#52525b",
        "card_border": BORDER,
        "badge_bg": "#1e1e26",
        "badge_fg": "#a1a1aa",
        "start_key": "start",
        "m_start_key": "m_start",
        "tab_suffix": "",
        "clients_mode": "free",
    },
    "pro": {
        "title": "VidaPilot PRO",
        "badge": "PRO",
        "dwm_border": "#eab308",
        "dwm_caption": "#fef08a",
        "hero_idle": "#9a7214",
        "hero_armed": "#facc15",
        "card_border": "#523e12",
        "badge_bg": "#33280c",
        "badge_fg": "#fef08a",
        "start_key": "start_pro",
        "m_start_key": "m_start_pro",
        "tab_suffix": "_pro",
        "clients_mode": "pro",
    },
    "team": {
        "title": "VidaPilot STUDIO",
        "badge": "STUDIO",
        "dwm_border": "#38bdf8",
        "dwm_caption": "#e0f2fe",
        "hero_idle": "#2b5a7c",
        "hero_armed": "#38bdf8",
        "card_border": "#243f56",
        "badge_bg": "#122636",
        "badge_fg": "#bae6fd",
        "start_key": "start_studio",
        "m_start_key": "m_start_studio",
        "tab_suffix": "_studio",
        "clients_mode": "team",
    },
}

WORKER_SLOT_COLORS = ["#facc15", "#38bdf8", "#22c55e", "#a855f7", "#f43f5e"]

SUPPORTER_TIER_STYLES = {
    "legend": ("#382b0c", "#fde047", "#ca8a04"),
    "diamond": ("#10283a", "#7dd3fc", "#38bdf8"),
    "gold": ("#33240c", "#fbbf24", "#d97706"),
    "backer": ("#102a1d", "#86efac", "#22c55e"),
    "supporter": ("#22222b", "#e4e4e7", "#52525b"),
}

UNIVERSAL_AI_PROMPT = """You are connected to my PC through VidaPilot.
Emit ONE JSON command inside <ai_pc_action>...</ai_pc_action> tags per step.

Browser actions (fast & exact):
- {"action":"browser_action","sub_action":"scan_elements"}
- {"action":"browser_action","sub_action":"click_by_id","element_id":1}
- {"action":"browser_action","sub_action":"type_by_id","element_id":2,"text":"hello"}
- {"action":"browser_action","sub_action":"scroll_page","direction":"down"}

Desktop PC actions (0-1000 normalized grid, 500,500 = screen center):
- {"action":"capture_screen"}
- {"action":"mouse_click","norm_x":500,"norm_y":500,"button":"left"}
- {"action":"mouse_move","norm_x":500,"norm_y":500}
- {"action":"mouse_scroll","clicks":-3}
- {"action":"keyboard_type","text":"hello world"}
- {"action":"keyboard_hotkey","hotkey":"ctrl+c"}
- {"action":"batch_actions","steps":[...up to 6 safe actions in ONE turn...]}

Safety rules:
- Always verify major steps with capture_screen and check the red crosshair.
- Never attempt to read passwords or bypass confirmation prompts."""


def _hex_to_rgb(hex_color: str) -> Tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def _rgb_to_colorref(hex_color: str) -> int:
    r, g, b = _hex_to_rgb(hex_color)
    return r | (g << 8) | (b << 16)


def _load_ui_font(size: int, bold: bool = True) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        [r"C:\Windows\Fonts\seguisb.ttf", r"C:\Windows\Fonts\segoeuib.ttf", r"C:\Windows\Fonts\arialbd.ttf"]
        if bold
        else [r"C:\Windows\Fonts\segoeui.ttf", r"C:\Windows\Fonts\arial.ttf"]
    )
    for p in candidates:
        try:
            return ImageFont.truetype(p, size)
        except Exception:
            continue
    return ImageFont.load_default()


def _make_box_photo(
    label: str,
    width: int,
    height: int,
    fill_rgb: Tuple[int, int, int],
    bg_hex: str = BG_CARD,
    text_color: Tuple[int, int, int, int] = (236, 236, 240, 255),
    border_rgba: Optional[Tuple[int, int, int, int]] = MATTE_BORDER,
    font_size: int = 12,
    radius: int = 8,
    bold: bool = True,
    dot_rgba: Optional[Tuple[int, int, int, int]] = None,
    fill_bottom_rgb: Optional[Tuple[int, int, int]] = None,
    top_highlight_rgba: Optional[Tuple[int, int, int, int]] = None,
) -> ImageTk.PhotoImage:
    scale = 4
    sw, sh = width * scale, height * scale
    rad = min(radius * scale, sh // 2 - scale)
    inset = scale

    base = Image.new("RGBA", (sw, sh), (*_hex_to_rgb(bg_hex), 255))
    mask = Image.new("L", (sw, sh), 0)
    ImageDraw.Draw(mask).rounded_rectangle([inset, inset, sw - inset - 1, sh - inset - 1], radius=rad, fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(0.45))

    if fill_bottom_rgb is not None:
        grad = Image.new("RGBA", (sw, sh), (*fill_rgb, 255))
        gd = ImageDraw.Draw(grad)
        r1, g1, b1 = fill_rgb
        r2, g2, b2 = fill_bottom_rgb
        denom = max(1, sh - 1)
        for yy in range(sh):
            t = yy / denom
            col = (
                int(r1 + (r2 - r1) * t),
                int(g1 + (g2 - g1) * t),
                int(b1 + (b2 - b1) * t),
                255,
            )
            gd.line([(0, yy), (sw, yy)], fill=col)
        base.paste(grad, (0, 0), mask=mask)
    else:
        base.paste(Image.new("RGBA", (sw, sh), (*fill_rgb, 255)), (0, 0), mask=mask)

    if top_highlight_rgba:
        hl = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
        hld = ImageDraw.Draw(hl, "RGBA")
        hld.line(
            [(inset + rad // 2, inset + scale), (sw - inset - rad // 2, inset + scale)],
            fill=top_highlight_rgba,
            width=max(2, scale // 2),
        )
        base = Image.alpha_composite(base, hl)

    if border_rgba:
        b_ov = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
        ImageDraw.Draw(b_ov, "RGBA").rounded_rectangle(
            [inset, inset, sw - inset - 1, sh - inset - 1],
            radius=rad,
            outline=border_rgba,
            width=scale,
        )
        b_ov = b_ov.filter(ImageFilter.GaussianBlur(0.3))
        base = Image.alpha_composite(base, b_ov)

    d = ImageDraw.Draw(base, "RGBA")
    font = _load_ui_font(font_size * scale, bold=bold)
    bbox = d.textbbox((0, 0), label, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]

    dot_d = int(6 * scale) if dot_rgba else 0
    dot_gap = int(7 * scale) if dot_rgba else 0
    total_w = dot_d + dot_gap + tw
    cur_x = (sw - total_w) / 2.0

    if dot_rgba:
        cy = sh / 2.0
        d.ellipse([cur_x, cy - dot_d / 2.0, cur_x + dot_d, cy + dot_d / 2.0], fill=dot_rgba)
        cur_x += dot_d + dot_gap

    ty = (sh - th) / 2.0 - bbox[1] - scale * 0.2
    d.text((cur_x - bbox[0], ty), label, font=font, fill=text_color)
    return ImageTk.PhotoImage(base.resize((width, height), Image.Resampling.LANCZOS))


def _make_box_pair(
    label: str,
    width: int,
    height: int,
    fill_rgb: Tuple[int, int, int] = MATTE_BTN,
    hover_rgb: Tuple[int, int, int] = MATTE_BTN_HOVER,
    bg_hex: str = BG_CARD,
    text_color: Tuple[int, int, int, int] = (236, 236, 240, 255),
    border_rgba: Optional[Tuple[int, int, int, int]] = MATTE_BORDER,
    hover_border_rgba: Optional[Tuple[int, int, int, int]] = MATTE_BORDER_HOVER,
    font_size: int = 13,
    radius: int = 8,
    bold: bool = True,
    dot_rgba: Optional[Tuple[int, int, int, int]] = None,
    fill_bottom_rgb: Optional[Tuple[int, int, int]] = None,
    hover_bottom_rgb: Optional[Tuple[int, int, int]] = None,
    top_highlight_rgba: Optional[Tuple[int, int, int, int]] = None,
) -> Tuple[ImageTk.PhotoImage, ImageTk.PhotoImage]:
    return (
        _make_box_photo(
            label, width, height, fill_rgb, bg_hex, text_color, border_rgba,
            font_size, radius, bold, dot_rgba, fill_bottom_rgb, top_highlight_rgba,
        ),
        _make_box_photo(
            label, width, height, hover_rgb, bg_hex, text_color, hover_border_rgba,
            font_size, radius, bold, dot_rgba, hover_bottom_rgb, top_highlight_rgba,
        ),
    )


def _make_gradient_bar(
    width: int,
    height: int,
    stops: list[Tuple[float, Tuple[int, int, int]]],
) -> ImageTk.PhotoImage:
    im = Image.new("RGB", (width, height))
    d = ImageDraw.Draw(im)
    for x in range(width):
        t = x / max(1, width - 1)
        col = stops[-1][1]
        for i in range(len(stops) - 1):
            t0, c0 = stops[i]
            t1, c1 = stops[i + 1]
            if t0 <= t <= t1:
                u = (t - t0) / max(1e-6, t1 - t0)
                col = (
                    int(c0[0] + (c1[0] - c0[0]) * u),
                    int(c0[1] + (c1[1] - c0[1]) * u),
                    int(c0[2] + (c1[2] - c0[2]) * u),
                )
                break
        d.line([(x, 0), (x, height - 1)], fill=col)
    return ImageTk.PhotoImage(im)


def _make_badge_photo(
    label: str,
    fill_rgb: Tuple[int, int, int],
    text_rgba: Tuple[int, int, int, int],
    border_rgba: Tuple[int, int, int, int],
    bg_hex: str = BG_CARD,
    height: int = 20,
    font_size: int = 9,
    pad_x: int = 8,
    radius: int = 6,
    emblem: Optional[str] = None,
) -> ImageTk.PhotoImage:
    scale = 4
    tmp = Image.new("RGBA", (10, 10))
    td = ImageDraw.Draw(tmp)
    font = _load_ui_font(font_size * scale, bold=True)
    bbox = td.textbbox((0, 0), label, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    emb_w = (10 * scale) if emblem else 0
    emb_gap = (4 * scale) if emblem else 0
    width = max(32, int((tw + emb_w + emb_gap) / scale) + pad_x * 2)
    sw, sh = width * scale, height * scale
    inset = scale // 2
    rad = min(radius * scale, sh // 2 - inset)

    base = Image.new("RGBA", (sw, sh), (*_hex_to_rgb(bg_hex), 255))
    mask = Image.new("L", (sw, sh), 0)
    ImageDraw.Draw(mask).rounded_rectangle([inset, inset, sw - inset - 1, sh - inset - 1], radius=rad, fill=255)
    base.paste(Image.new("RGBA", (sw, sh), (*fill_rgb, 255)), (0, 0), mask=mask)
    b_ov = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    ImageDraw.Draw(b_ov, "RGBA").rounded_rectangle(
        [inset, inset, sw - inset - 1, sh - inset - 1],
        radius=rad,
        outline=border_rgba,
        width=max(2, scale // 2 + 1),
    )
    base = Image.alpha_composite(base, b_ov)
    d = ImageDraw.Draw(base, "RGBA")

    total_w = emb_w + emb_gap + tw
    cur_x = (sw - total_w) / 2.0
    if emblem:
        cx = cur_x + emb_w / 2.0
        cy = sh / 2.0
        r_out = 4.2 * scale
        r_in = 1.6 * scale
        if emblem == "star":
            pts = [
                (cx, cy - r_out),
                (cx + r_in, cy - r_in),
                (cx + r_out, cy),
                (cx + r_in, cy + r_in),
                (cx, cy + r_out),
                (cx - r_in, cy + r_in),
                (cx - r_out, cy),
                (cx - r_in, cy - r_in),
            ]
            d.polygon(pts, fill=text_rgba)
        elif emblem == "diamond":
            pts = [
                (cx, cy - r_out),
                (cx + r_out * 0.85, cy),
                (cx, cy + r_out),
                (cx - r_out * 0.85, cy),
            ]
            d.polygon(pts, fill=text_rgba)
        cur_x += emb_w + emb_gap

    ty = (sh - th) / 2.0 - bbox[1] - scale * 0.1
    d.text((cur_x - bbox[0], ty), label, font=font, fill=text_rgba)
    return ImageTk.PhotoImage(base.resize((width, height), Image.Resampling.LANCZOS))


def _make_sad_face_photo(size: int = 68, bg_hex: str = BG_CARD_ALT) -> ImageTk.PhotoImage:
    scale = 4
    s = size * scale
    im = Image.new("RGBA", (s, s), (*_hex_to_rgb(bg_hex), 255))
    d = ImageDraw.Draw(im, "RGBA")
    pad = 5 * scale
    d.ellipse([pad, pad, s - pad, s - pad], fill=(26, 26, 35, 255), outline=(74, 74, 92, 255), width=2 * scale)
    # Soft eyebrows
    d.line([(20 * scale, 26 * scale), (28 * scale, 22.5 * scale)], fill=(156, 163, 175, 255), width=2 * scale)
    d.line([(48 * scale, 26 * scale), (40 * scale, 22.5 * scale)], fill=(156, 163, 175, 255), width=2 * scale)
    # Eyes
    er = 2.6 * scale
    d.ellipse([25 * scale - er, 33 * scale - er, 25 * scale + er, 33 * scale + er], fill=(244, 244, 246, 255))
    d.ellipse([43 * scale - er, 33 * scale - er, 43 * scale + er, 33 * scale + er], fill=(244, 244, 246, 255))
    # Smooth downturned arc
    d.arc([23 * scale, 42 * scale, 45 * scale, 56 * scale], start=195, end=345, fill=(250, 204, 21, 255), width=int(2.6 * scale))
    return ImageTk.PhotoImage(im.resize((size, size), Image.Resampling.LANCZOS))


def _round_image(img: Image.Image, target_w: int, target_h: int, radius: int = 8, bg_hex: str = BG_CARD_ALT) -> Image.Image:
    canvas = Image.new("RGBA", (target_w, target_h), (*_hex_to_rgb(bg_hex), 255))
    fit = img.convert("RGBA").copy()
    fit.thumbnail((target_w, target_h), Image.Resampling.LANCZOS)
    canvas.paste(fit, ((target_w - fit.width) // 2, (target_h - fit.height) // 2))
    s = 4
    mask = Image.new("L", (target_w * s, target_h * s), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, target_w * s - 1, target_h * s - 1], radius=radius * s, fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(0.75)).resize((target_w, target_h), Image.Resampling.LANCZOS)
    out = Image.new("RGBA", (target_w, target_h), (*_hex_to_rgb(BG_CARD), 255))
    out.paste(canvas, (0, 0), mask=mask)
    return out


class _BoxButton(tk.Label):
    def __init__(
        self,
        parent: tk.Widget,
        photos: Tuple[ImageTk.PhotoImage, ImageTk.PhotoImage],
        command: Callable[[], None],
        bg: str,
    ) -> None:
        self._normal, self._hover = photos
        super().__init__(parent, image=self._normal, bg=bg, bd=0, highlightthickness=0, cursor="hand2")
        self._command = command
        self.bind("<Button-1>", lambda _e: self._command())
        self.bind("<Enter>", lambda _e: self.configure(image=self._hover))
        self.bind("<Leave>", lambda _e: self.configure(image=self._normal))

    def set_photos(self, photos: Tuple[ImageTk.PhotoImage, ImageTk.PhotoImage]) -> None:
        self._normal, self._hover = photos
        self.configure(image=self._normal)


class _RoundedCard(tk.Canvas):
    def __init__(
        self,
        parent: tk.Widget,
        fill_hex: str = BG_CARD,
        border_hex: str = BORDER,
        outer_bg: str = BG_OBSIDIAN,
        radius: int = 12,
        pad_x: int = 16,
        pad_y: int = 14,
    ) -> None:
        super().__init__(parent, bg=outer_bg, bd=0, highlightthickness=0)
        self._fill_hex = fill_hex
        self._border_hex = border_hex
        self._outer_bg = outer_bg
        self._radius = radius
        self._pad_x = pad_x
        self._pad_y = pad_y
        self._bg_photo: Optional[ImageTk.PhotoImage] = None
        self._last_key: Optional[Tuple[int, int, str]] = None
        self._redraw_job: Optional[str] = None

        self.body = tk.Frame(self, bg=fill_hex, bd=0, highlightthickness=0)
        self._win_id = self.create_window(pad_x, pad_y, window=self.body, anchor="nw")
        self.body.bind("<Configure>", self._sync_height)
        self.bind("<Configure>", self._schedule_redraw)

    def set_border_color(self, border_hex: str) -> None:
        if border_hex != self._border_hex:
            self._border_hex = border_hex
            self._last_key = None
            self._do_redraw()

    def _sync_height(self, _evt=None) -> None:
        req_h = self.body.winfo_reqheight() + self._pad_y * 2
        if int(float(self.cget("height") or 0)) != req_h:
            self.configure(height=req_h)
        self._schedule_redraw()

    def _schedule_redraw(self, event=None) -> None:
        w = event.width if event is not None else self.winfo_width()
        h = self.body.winfo_reqheight() + self._pad_y * 2
        if w < 18 or h < 18:
            return
        self.itemconfigure(self._win_id, width=max(8, w - self._pad_x * 2))
        if self._last_key is None:
            self._do_redraw(w_override=w)
            return
        if self._redraw_job is not None:
            try:
                self.after_cancel(self._redraw_job)
            except Exception:
                pass
        self._redraw_job = self.after(16, self._do_redraw)

    def _do_redraw(self, w_override: Optional[int] = None) -> None:
        self._redraw_job = None
        w = w_override if w_override is not None else self.winfo_width()
        h = self.body.winfo_reqheight() + self._pad_y * 2
        if w < 18 or h < 18:
            return
        self.itemconfigure(self._win_id, width=max(8, w - self._pad_x * 2))
        key = (w, h, self._border_hex)
        if key == self._last_key:
            return
        self._last_key = key

        scale = 2
        sw, sh = w * scale, h * scale
        r = min(self._radius * scale, min(sw, sh) // 2 - scale)
        im = Image.new("RGBA", (sw, sh), (*_hex_to_rgb(self._outer_bg), 255))
        mask = Image.new("L", (sw, sh), 0)
        ImageDraw.Draw(mask).rounded_rectangle([scale, scale, sw - scale - 1, sh - scale - 1], radius=r, fill=255)
        mask = mask.filter(ImageFilter.GaussianBlur(0.35))
        im.paste(Image.new("RGBA", (sw, sh), (*_hex_to_rgb(self._fill_hex), 255)), (0, 0), mask=mask)

        b_ov = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
        ImageDraw.Draw(b_ov, "RGBA").rounded_rectangle(
            [scale, scale, sw - scale - 1, sh - scale - 1],
            radius=r,
            outline=(*_hex_to_rgb(self._border_hex), 255),
            width=scale,
        )
        b_ov = b_ov.filter(ImageFilter.GaussianBlur(0.25))
        im = Image.alpha_composite(im, b_ov)

        self._bg_photo = ImageTk.PhotoImage(im.resize((w, h), Image.Resampling.LANCZOS))
        self.delete("card_bg")
        self.create_image(0, 0, image=self._bg_photo, anchor="nw", tags="card_bg")
        self.tag_lower("card_bg")


class SafetyHUDApp:
    """VidaPilot — Minimalist 3-tab Windows 11 Desktop Companion."""

    def __init__(
        self,
        safety: SafetyManager,
        controller: PCController,
        server: BridgeServer,
        port: int = 8765,
        on_close: Optional[Callable[[], None]] = None,
        initial_mode: str = "full",
        license_mgr: Optional[LicenseManager] = None,
    ) -> None:
        self.safety = safety
        self.controller = controller
        self.server = server
        self.port = port
        self._on_close = on_close
        self.license_mgr = license_mgr or server.license_mgr

        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("vidapilot.desktop.1")
        except Exception:
            pass

        effective_mode = (
            "mini"
            if initial_mode == "mini"
            else (self.safety.view_mode if self.safety.view_mode in ("full", "mini") else "full")
        )
        self.root = tk.Tk()
        self.root.title("VidaPilot")
        if effective_mode != "mini":
            self._set_locked_size(self.root, 480, 538)
        else:
            self._set_locked_size(self.root, 404, 198)
        self.root.configure(bg=BG_OBSIDIAN)
        self._pinned = bool(self.safety.pinned)
        self.root.attributes("-topmost", self._pinned)
        self.root.protocol("WM_DELETE_WINDOW", self._handle_close)

        self._view_mode = "full"
        self._active_tab = "control"
        self._preview_photo: Optional[ImageTk.PhotoImage] = None
        self._app_icon_photo: Optional[ImageTk.PhotoImage] = None
        self._app_icon_photos: dict[str, ImageTk.PhotoImage] = {}
        self._last_icon_theme: Optional[str] = None
        self._btns: dict[str, Tuple[ImageTk.PhotoImage, ImageTk.PhotoImage]] = {}
        self._tab_btns: dict[str, _BoxButton] = {}
        self._seg_btns: dict[str, _BoxButton] = {}
        self._vis_btns: dict[str, _BoxButton] = {}
        self._tab_frames: dict[str, tk.Frame] = {}
        self._active_approval_id: Optional[str] = None
        self._token_visible = False
        self._log_entries: list[str] = []
        self._clients: list[dict] = []
        self._clients_sig: Optional[tuple] = None
        self._preview_theme: Optional[str] = None
        self._active_theme_key = "free"
        self._is_armed = False
        self._prev_btns: dict[str, _BoxButton] = {}

        self._apply_window_icon("free")
        self._apply_current_dwm()
        self.root.bind("<Map>", lambda _e: self._apply_current_dwm())
        self.root.bind("<FocusIn>", lambda _e: self._apply_current_dwm())
        self.root.bind("<FocusOut>", lambda _e: self._apply_current_dwm())

        self._prepare_buttons()
        self._build_ui()

        if effective_mode == "mini":
            self._set_view_mode("mini", persist=False)

        self.safety.on_state_change(lambda st: self.root.after(0, lambda: self._render_state(st)))
        self.safety.on_log(lambda entry: self.root.after(0, lambda: self._append_log(entry)))
        self.safety.on_emergency_stop(lambda reason: self.root.after(0, lambda: self._on_estop_ui(reason)))

        self._render_state(self.safety.get_state())
        self._render_clients(self.server.get_connected_clients())
        self._refresh_license_ui()
        self._refresh_protocol_status()
        self._periodic_refresh()

    @staticmethod
    def _icon_paths_for_theme(theme_key: str) -> Tuple[Path, Path]:
        base_dir = get_resource_dir()
        mapping = {
            "free": ("app_icon.png", "app_icon.ico"),
            "pro": ("app_icon_pro.png", "app_icon_pro.ico"),
            "team": ("app_icon_studio.png", "app_icon_studio.ico"),
        }
        png_name, ico_name = mapping.get(theme_key, mapping["free"])
        png_path = base_dir / png_name
        ico_path = base_dir / ico_name
        if not png_path.exists():
            png_path = base_dir / "app_icon.png"
        if not ico_path.exists():
            ico_path = base_dir / "app_icon.ico"
        return png_path, ico_path

    def _apply_window_icon(self, theme_key: str = "free") -> None:
        if theme_key == self._last_icon_theme:
            return
        png_path, ico_path = self._icon_paths_for_theme(theme_key)
        try:
            if png_path.exists():
                photo = self._app_icon_photos.get(theme_key)
                if photo is None:
                    im = Image.open(png_path).convert("RGBA")
                    photo = ImageTk.PhotoImage(im.resize((64, 64), Image.Resampling.LANCZOS))
                    self._app_icon_photos[theme_key] = photo
                self._app_icon_photo = photo
                self.root.iconphoto(True, photo)
            if ico_path.exists():
                self.root.iconbitmap(str(ico_path))
            self._last_icon_theme = theme_key
        except Exception:
            pass

    @staticmethod
    def _set_locked_size(win: tk.Misc, w: int, h: int) -> None:
        win.minsize(1, 1)
        win.maxsize(10000, 10000)
        win.geometry(f"{w}x{h}")
        win.minsize(w, h)
        win.maxsize(w, h)

    def _apply_current_dwm(self) -> None:
        theme = TIER_THEMES.get(self._active_theme_key, TIER_THEMES["free"])
        self._apply_dwm_seamless(self.root, theme["dwm_border"], theme["dwm_caption"])

    @staticmethod
    def _apply_dwm_seamless(win, border_hex: str = BORDER, caption_text_hex: str = "#9ca3af") -> None:
        try:
            win.update_idletasks()
            hwnd = ctypes.windll.user32.GetParent(win.winfo_id()) or win.winfo_id()
            # Disable only the Maximize box; keep WS_THICKFRAME so Win11 rounded corners & DWM caption stay intact.
            style = ctypes.windll.user32.GetWindowLongW(hwnd, -16)
            if style & 0x00010000:
                ctypes.windll.user32.SetWindowLongW(hwnd, -16, style & ~0x00010000)
                ctypes.windll.user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, 0x0027)
            dwm = ctypes.windll.dwmapi
            dwm.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(ctypes.c_int(1)), 4)
            dwm.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(ctypes.c_int(2)), 4)
            dwm.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(ctypes.c_int(_rgb_to_colorref(border_hex))), 4)
            dwm.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(ctypes.c_int(_rgb_to_colorref(BG_OBSIDIAN))), 4)
            dwm.DwmSetWindowAttribute(hwnd, 36, ctypes.byref(ctypes.c_int(_rgb_to_colorref(caption_text_hex))), 4)
        except Exception:
            pass

    def _prepare_buttons(self) -> None:
        dark = (9, 9, 11, 255)
        light = (244, 244, 246, 255)
        muted = (161, 161, 174, 255)
        yellow = (250, 204, 21)
        yellow_h = (253, 224, 71)
        cyan = (56, 189, 248)
        cyan_h = (125, 211, 252)
        cyan_dark = (8, 47, 73, 255)

        # Header navigation tabs (5 balanced tabs fitting cleanly in 480px)
        for tab_key, tab_lbl, tab_w in (
            ("control", "Control", 60),
            ("vision", "Vision", 52),
            ("rules", "Rules", 48),
            ("plans", "Plans", 48),
            ("help", "Help", 46),
        ):
            self._btns[f"tab_{tab_key}_on"] = _make_box_pair(
                tab_lbl, tab_w, 32, (36, 36, 45), (42, 42, 52), BG_OBSIDIAN, light, (56, 56, 68, 255), (72, 72, 86, 255), font_size=12, radius=8, bold=True
            )
            self._btns[f"tab_{tab_key}_on_pro"] = _make_box_pair(
                tab_lbl, tab_w, 32, (48, 37, 12), (58, 45, 16), BG_OBSIDIAN, (254, 240, 138, 255), (180, 131, 24, 255), (234, 179, 8, 255), font_size=12, radius=8, bold=True
            )
            self._btns[f"tab_{tab_key}_on_studio"] = _make_box_pair(
                tab_lbl, tab_w, 32, (16, 38, 54), (22, 50, 72), BG_OBSIDIAN, (186, 230, 253, 255), (56, 189, 248, 255), (125, 211, 252, 255), font_size=12, radius=8, bold=True
            )
            self._btns[f"tab_{tab_key}_off"] = _make_box_pair(
                tab_lbl, tab_w, 32, (17, 17, 20), (26, 26, 34), BG_OBSIDIAN, muted, None, None, font_size=12, radius=8, bold=False
            )

        # Header shimmer bars (1px Free, 2px metallic Pro Gold & Studio Titanium)
        self._shimmer_bars = {
            "free": _make_gradient_bar(448, 1, [(0.0, _hex_to_rgb(HAIRLINE)), (1.0, _hex_to_rgb(HAIRLINE))]),
            "pro": _make_gradient_bar(448, 2, [
                (0.0, (42, 30, 6)),
                (0.25, (202, 138, 4)),
                (0.5, (254, 240, 138)),
                (0.75, (202, 138, 4)),
                (1.0, (42, 30, 6)),
            ]),
            "team": _make_gradient_bar(448, 2, [
                (0.0, (10, 37, 56)),
                (0.25, (2, 132, 199)),
                (0.5, (224, 242, 254)),
                (0.75, (2, 132, 199)),
                (1.0, (10, 37, 56)),
            ]),
        }

        # Crisp supersampled hero & mini tier badges with vector emblems
        self._badge_photos = {
            "pro": _make_badge_photo("PRO", (56, 42, 12), (254, 240, 138, 255), (234, 179, 8, 255), emblem="star"),
            "pro_preview": _make_badge_photo("PRO PREVIEW", (56, 42, 12), (254, 240, 138, 255), (234, 179, 8, 255), emblem="star"),
            "team": _make_badge_photo("STUDIO", (16, 40, 58), (186, 230, 253, 255), (56, 189, 248, 255), emblem="diamond"),
            "team_preview": _make_badge_photo("STUDIO PREVIEW", (16, 40, 58), (186, 230, 253, 255), (56, 189, 248, 255), emblem="diamond"),
            "mini_pro": _make_badge_photo("PRO", (56, 42, 12), (254, 240, 138, 255), (234, 179, 8, 255), height=18, font_size=8, pad_x=6, radius=5),
            "mini_team": _make_badge_photo("STUDIO", (16, 40, 58), (186, 230, 253, 255), (56, 189, 248, 255), height=18, font_size=8, pad_x=6, radius=5),
        }

        # Header utility boxes (11px font)
        self._btns["pin_on"] = _make_box_pair(
            "Pinned", 72, 32, (28, 28, 35), (38, 38, 47), BG_OBSIDIAN, light, MATTE_BORDER, MATTE_BORDER_HOVER, font_size=11, radius=8, bold=True, dot_rgba=(250, 204, 21, 255)
        )
        self._btns["pin_off"] = _make_box_pair(
            "Pin", 54, 32, (17, 17, 20), (28, 28, 35), BG_OBSIDIAN, muted, None, MATTE_BORDER, font_size=11, radius=8, bold=False, dot_rgba=(82, 82, 91, 255)
        )
        self._btns["view_mini"] = _make_box_pair(
            "Mini", 48, 32, MATTE_BTN, MATTE_BTN_HOVER, BG_OBSIDIAN, light, MATTE_BORDER, MATTE_BORDER_HOVER, font_size=11, radius=8, bold=False
        )
        self._btns["view_full"] = _make_box_pair(
            "Full View", 86, 32, MATTE_BTN, MATTE_BTN_HOVER, BG_OBSIDIAN, light, MATTE_BORDER, MATTE_BORDER_HOVER, font_size=11, radius=8, bold=False
        )

        # Hero CTAs (Free matte yellow, PRO metallic champagne-gold, STUDIO metallic titanium-cyan)
        self._btns["start"] = _make_box_pair(
            "Start Control", 204, 40, yellow, yellow_h, BG_CARD, dark, None, None, font_size=13, radius=8, bold=True
        )
        self._btns["start_pro"] = _make_box_pair(
            "Start Control", 204, 40, (254, 240, 138), (254, 249, 195), BG_CARD, (20, 14, 4, 255),
            (253, 224, 71, 220), (254, 240, 138, 255), font_size=13, radius=8, bold=True,
            fill_bottom_rgb=(202, 138, 4), hover_bottom_rgb=(234, 179, 8), top_highlight_rgba=(255, 255, 235, 170),
        )
        self._btns["start_studio"] = _make_box_pair(
            "Start Control", 204, 40, (186, 230, 253), (224, 242, 254), BG_CARD, cyan_dark,
            (125, 211, 252, 220), (186, 230, 253, 255), font_size=13, radius=8, bold=True,
            fill_bottom_rgb=(2, 132, 199), hover_bottom_rgb=(14, 165, 233), top_highlight_rgba=(240, 249, 255, 180),
        )
        self._btns["pause"] = _make_box_pair(
            "Pause Control", 204, 40, MATTE_ELEVATED, MATTE_ELEVATED_HOVER, BG_CARD, light, (68, 68, 82, 255), (88, 88, 104, 255), font_size=13, radius=8, bold=True
        )
        self._btns["stop_soft"] = _make_box_pair(
            "Stop  (F12)", 196, 40, MATTE_BTN, MATTE_BTN_HOVER, BG_CARD, muted, MATTE_BORDER, MATTE_BORDER_HOVER, font_size=13, radius=8, bold=True
        )
        self._btns["stop_live"] = _make_box_pair(
            "Stop  (F12)", 196, 40, (220, 38, 38), (239, 68, 68), BG_CARD, (255, 255, 255, 255), None, None, font_size=13, radius=8, bold=True
        )

        # 4-segment inline Protection Mode buttons (11px font)
        for key, lbl, _desc in MODE_SEGMENTS:
            self._btns[f"seg_{key}_on"] = _make_box_pair(
                lbl, 98, 31, (40, 40, 50), (48, 48, 60), BG_CARD_ALT, (250, 204, 21, 255), (66, 66, 80, 255), (82, 82, 98, 255), font_size=11, radius=7, bold=True
            )
            self._btns[f"seg_{key}_off"] = _make_box_pair(
                lbl, 98, 31, (17, 17, 21), (26, 26, 34), BG_CARD_ALT, muted, None, None, font_size=11, radius=7, bold=False
            )

        # Mini Mode buttons
        self._btns["m_start"] = _make_box_pair("Start", 172, 36, yellow, yellow_h, BG_CARD, dark, None, None, font_size=12, radius=8, bold=True)
        self._btns["m_start_pro"] = _make_box_pair(
            "Start", 172, 36, (254, 240, 138), (254, 249, 195), BG_CARD, (20, 14, 4, 255),
            (253, 224, 71, 220), (254, 240, 138, 255), font_size=12, radius=8, bold=True,
            fill_bottom_rgb=(202, 138, 4), hover_bottom_rgb=(234, 179, 8), top_highlight_rgba=(255, 255, 235, 170),
        )
        self._btns["m_start_studio"] = _make_box_pair(
            "Start", 172, 36, (186, 230, 253), (224, 242, 254), BG_CARD, cyan_dark,
            (125, 211, 252, 220), (186, 230, 253, 255), font_size=12, radius=8, bold=True,
            fill_bottom_rgb=(2, 132, 199), hover_bottom_rgb=(14, 165, 233), top_highlight_rgba=(240, 249, 255, 180),
        )
        self._btns["m_pause"] = _make_box_pair("Pause", 172, 36, MATTE_ELEVATED, MATTE_ELEVATED_HOVER, BG_CARD, light, (68, 68, 82, 255), (88, 88, 104, 255), font_size=12, radius=8, bold=True)
        self._btns["m_stop_soft"] = _make_box_pair("Stop  (F12)", 158, 36, MATTE_BTN, MATTE_BTN_HOVER, BG_CARD, muted, MATTE_BORDER, MATTE_BORDER_HOVER, font_size=12, radius=8, bold=True)
        self._btns["m_stop_live"] = _make_box_pair("Stop  (F12)", 158, 36, (220, 38, 38), (239, 68, 68), BG_CARD, (255, 255, 255, 255), None, None, font_size=12, radius=8, bold=True)
        self._btns["m_copy"] = _make_box_pair("Copy Token", 104, 28, MATTE_BTN, MATTE_BTN_HOVER, BG_OBSIDIAN, muted, MATTE_BORDER, MATTE_BORDER_HOVER, font_size=11, radius=7, bold=False)

        # Pairing utility buttons (11px font)
        self._btns["show_tok"] = _make_box_pair("Show", 62, 32, MATTE_BTN, MATTE_BTN_HOVER, BG_CARD, muted, MATTE_BORDER, MATTE_BORDER_HOVER, font_size=11, radius=8, bold=False)
        self._btns["copy_tok"] = _make_box_pair("Copy", 68, 32, MATTE_ELEVATED, MATTE_ELEVATED_HOVER, BG_CARD, light, (64, 64, 78, 255), (84, 84, 100, 255), font_size=11, radius=8, bold=True)
        self._btns["launch"] = _make_box_pair("Auto-Launch", 112, 30, MATTE_BTN, MATTE_BTN_HOVER, BG_CARD, muted, MATTE_BORDER, MATTE_BORDER_HOVER, font_size=11, radius=7, bold=False)
        self._btns["quick_ai"] = _make_box_pair("Copy AI Prompt", 134, 30, MATTE_BTN, MATTE_BTN_HOVER, BG_CARD, light, MATTE_BORDER, MATTE_BORDER_HOVER, font_size=11, radius=7, bold=True)

        # Vision & Help buttons (12px font)
        self._btns["capture"] = _make_box_pair("Capture", 84, 32, MATTE_ELEVATED, MATTE_ELEVATED_HOVER, BG_CARD, light, (64, 64, 78, 255), (84, 84, 100, 255), font_size=12, radius=8, bold=True)
        self._btns["copy_ai_lg"] = _make_box_pair("Copy Prompt for Any AI Chat", 412, 38, yellow, yellow_h, BG_CARD, dark, None, None, font_size=12, radius=8, bold=True)
        self._btns["copy_ai_ok"] = _make_box_pair("Copied to Clipboard", 412, 38, (22, 163, 74), (34, 197, 94), BG_CARD, (5, 46, 22, 255), None, None, font_size=12, radius=8, bold=True)
        self._btns["copy_mcp"] = _make_box_pair("Copy MCP Config JSON", 412, 36, MATTE_ELEVATED, MATTE_ELEVATED_HOVER, BG_CARD, light, (64, 64, 78, 255), (84, 84, 100, 255), font_size=12, radius=8, bold=True)
        self._btns["copy_mcp_ok"] = _make_box_pair("MCP JSON Copied", 412, 36, (22, 163, 74), (34, 197, 94), BG_CARD, (5, 46, 22, 255), None, None, font_size=12, radius=8, bold=True)

        # Approval & Footer (11px–12px)
        self._btns["approve"] = _make_box_pair("Approve Once", 196, 36, yellow, yellow_h, "#201a0a", dark, None, None, font_size=12, radius=8, bold=True)
        self._btns["deny"] = _make_box_pair("Deny & Disarm", 196, 36, (220, 38, 38), (239, 68, 68), "#201a0a", (255, 255, 255, 255), None, None, font_size=12, radius=8, bold=True)
        self._btns["disconnect"] = _make_box_pair(
            "Disconnect", 80, 26, (34, 24, 28), (74, 26, 30), BG_CARD_ALT, (244, 180, 184, 255), (86, 40, 46, 255), (185, 28, 28, 255), font_size=10, radius=6, bold=True
        )
        self._btns["support"] = _make_box_pair("Supporters", 218, 34, MATTE_BTN, MATTE_BTN_HOVER, BG_OBSIDIAN, muted, MATTE_BORDER, MATTE_BORDER_HOVER, font_size=11, radius=8, bold=False)
        self._btns["custom_tool"] = _make_box_pair("Request Custom Tool", 218, 34, MATTE_BTN, MATTE_BTN_HOVER, BG_OBSIDIAN, light, MATTE_BORDER, MATTE_BORDER_HOVER, font_size=11, radius=8, bold=True)
        self._btns["activate_pro"] = _make_box_pair("Activate", 80, 30, yellow, yellow_h, BG_CARD, dark, None, None, font_size=11, radius=7, bold=True)
        self._btns["deactivate_pro"] = _make_box_pair("Deactivate", 88, 30, MATTE_BTN, MATTE_BTN_HOVER, BG_CARD, muted, MATTE_BORDER, MATTE_BORDER_HOVER, font_size=11, radius=7, bold=False)

        # Plans storefront & License Key buttons
        self._btns["buy_pro"] = _make_box_pair(
            "Buy Pro — $10", 112, 30, (254, 240, 138), (254, 249, 195), BG_CARD, (20, 14, 4, 255),
            (253, 224, 71, 200), (254, 240, 138, 255), font_size=11, radius=7, bold=True,
            fill_bottom_rgb=(202, 138, 4), hover_bottom_rgb=(234, 179, 8), top_highlight_rgba=(255, 255, 235, 150),
        )
        self._btns["buy_studio"] = _make_box_pair(
            "Buy Studio — $29", 126, 30, (186, 230, 253), (224, 242, 254), BG_CARD, cyan_dark,
            (125, 211, 252, 200), (186, 230, 253, 255), font_size=11, radius=7, bold=True,
            fill_bottom_rgb=(2, 132, 199), hover_bottom_rgb=(14, 165, 233), top_highlight_rgba=(240, 249, 255, 160),
        )
        self._btns["buy_support"] = _make_box_pair(
            "Support", 76, 30, MATTE_ELEVATED, MATTE_ELEVATED_HOVER, BG_CARD, light, (64, 64, 78, 255), (84, 84, 100, 255), font_size=11, radius=7, bold=True
        )
        self._btns["supporters_btn"] = _make_box_pair(
            "Supporters", 88, 30, MATTE_BTN, MATTE_BTN_HOVER, BG_CARD, muted, MATTE_BORDER, MATTE_BORDER_HOVER, font_size=11, radius=7, bold=False
        )
        self._btns["clear_cursors"] = _make_box_pair(
            "Clear Cursors", 96, 26, MATTE_BTN, MATTE_BTN_HOVER, BG_CARD, light, MATTE_BORDER, MATTE_BORDER_HOVER, font_size=10, radius=6, bold=True
        )
        self._btns["disconnect_all"] = _make_box_pair(
            "Disconnect All", 98, 26, (34, 24, 28), (74, 26, 30), BG_CARD, (244, 180, 184, 255), (86, 40, 46, 255), (185, 28, 28, 255), font_size=10, radius=6, bold=True
        )
        self._btns["export_audit"] = _make_box_pair(
            "Export Audit", 92, 26, (16, 38, 54), (24, 54, 76), BG_CARD, (186, 230, 253, 255), (42, 92, 128, 255), (56, 189, 248, 255), font_size=10, radius=6, bold=True
        )
        self._btns["turbo_locked"] = _make_box_pair(
            "Turbo 80ms (Pro)", 120, 26, (22, 22, 28), (32, 32, 40), BG_CARD, TEXT_DIM_RGB := (142, 142, 156, 255), MATTE_BORDER, MATTE_BORDER_HOVER, font_size=10, radius=6, bold=False
        )
        self._btns["turbo_off"] = _make_box_pair(
            "Turbo 80ms: Off", 112, 26, (24, 24, 30), (34, 34, 42), BG_CARD, muted, MATTE_BORDER, MATTE_BORDER_HOVER, font_size=10, radius=6, bold=False, dot_rgba=(100, 100, 112, 255)
        )
        self._btns["turbo_on"] = _make_box_pair(
            "Turbo 80ms: On", 112, 26, (48, 37, 12), (60, 47, 16), BG_CARD, (254, 240, 138, 255), (180, 131, 24, 255), (234, 179, 8, 255), font_size=10, radius=6, bold=True, dot_rgba=(250, 204, 21, 255)
        )
        self._btns["become_supporter"] = _make_box_pair(
            "Become Supporter #1", 220, 38, (254, 240, 138), (254, 249, 195), BG_CARD, (20, 14, 4, 255),
            (253, 224, 71, 200), (254, 240, 138, 255), font_size=12, radius=8, bold=True,
            fill_bottom_rgb=(202, 138, 4), hover_bottom_rgb=(234, 179, 8), top_highlight_rgba=(255, 255, 235, 160),
        )
        self._btns["support_wall_btn"] = _make_box_pair(
            "Support VidaPilot", 180, 36, yellow, yellow_h, BG_CARD, dark, None, None, font_size=12, radius=8, bold=True
        )
        self._btns["plan_active_pro"] = _make_box_pair(
            "Pro Active ✓", 102, 30, (44, 36, 14), (54, 44, 18), BG_CARD, (253, 224, 71, 255), (161, 98, 7, 255), (202, 138, 4, 255), font_size=11, radius=7, bold=True
        )
        self._btns["plan_active_studio"] = _make_box_pair(
            "Studio Active ✓", 118, 30, (18, 38, 54), (24, 50, 72), BG_CARD, (125, 211, 252, 255), (56, 189, 248, 255), (125, 211, 252, 255), font_size=11, radius=7, bold=True
        )
        self._btns["activate_key"] = _make_box_pair(
            "Activate", 74, 30, yellow, yellow_h, BG_CARD, dark, None, None, font_size=11, radius=7, bold=True
        )
        self._btns["paste_activate"] = _make_box_pair(
            "Paste & Activate", 118, 30, MATTE_ELEVATED, MATTE_ELEVATED_HOVER, BG_CARD, light, (64, 64, 78, 255), (84, 84, 100, 255), font_size=11, radius=7, bold=True
        )
        for pkey, plbl, pw, on_fill, on_fg, on_bdr in (
            ("free", "Free", 54, (40, 40, 50), light, (72, 72, 86, 255)),
            ("pro", "Pro", 52, (48, 38, 12), (253, 224, 71, 255), (161, 98, 7, 255)),
            ("team", "Studio", 62, (16, 40, 58), (125, 211, 252, 255), (56, 189, 248, 255)),
        ):
            self._btns[f"prev_{pkey}_on"] = _make_box_pair(
                plbl, pw, 26, on_fill, on_fill, BG_CARD, on_fg, on_bdr, on_bdr, font_size=10, radius=6, bold=True
            )
            self._btns[f"prev_{pkey}_off"] = _make_box_pair(
                plbl, pw, 26, (20, 20, 25), (30, 30, 38), BG_CARD, muted, MATTE_BORDER, MATTE_BORDER_HOVER, font_size=10, radius=6, bold=False
            )

        # Compact Auto-Start toggle & 1-click Allow Control prompt
        self._btns["autostart_off"] = _make_box_pair(
            "Auto-Start: Off", 108, 24, (24, 24, 30), (34, 34, 42), BG_CARD, muted, MATTE_BORDER, MATTE_BORDER_HOVER, font_size=10, radius=6, bold=False, dot_rgba=(100, 100, 112, 255)
        )
        self._btns["autostart_on"] = _make_box_pair(
            "Auto-Start: On", 108, 24, (44, 38, 16), (56, 48, 20), BG_CARD, (250, 204, 21, 255), (133, 77, 14, 255), (161, 98, 7, 255), font_size=10, radius=6, bold=True, dot_rgba=(250, 204, 21, 255)
        )
        self._btns["arm_allow"] = _make_box_pair("Allow", 68, 28, yellow, yellow_h, "#201a0a", dark, None, None, font_size=11, radius=6, bold=True)
        self._btns["arm_ignore"] = _make_box_pair("Ignore", 64, 28, (34, 28, 16), (48, 40, 22), "#201a0a", muted, (100, 74, 24, 255), (133, 98, 30, 255), font_size=11, radius=6, bold=False)

        # Rules tab controls
        for vkey in ("eco", "balanced", "crisp"):
            vlbl = VISION_PRESETS[vkey]["label"]
            self._btns[f"vis_{vkey}_on"] = _make_box_pair(
                vlbl, 130, 31, (40, 40, 50), (48, 48, 60), BG_CARD_ALT, (250, 204, 21, 255), (66, 66, 80, 255), (82, 82, 98, 255), font_size=11, radius=7, bold=True
            )
            self._btns[f"vis_{vkey}_off"] = _make_box_pair(
                vlbl, 130, 31, (17, 17, 21), (26, 26, 34), BG_CARD_ALT, muted, None, None, font_size=11, radius=7, bold=False
            )
        self._btns["save_rules"] = _make_box_pair("Save Rules", 112, 32, yellow, yellow_h, BG_CARD, dark, None, None, font_size=11, radius=7, bold=True)
        self._btns["reset_rules"] = _make_box_pair("Reset", 76, 32, MATTE_BTN, MATTE_BTN_HOVER, BG_CARD, muted, MATTE_BORDER, MATTE_BORDER_HOVER, font_size=11, radius=7, bold=False)
        self._btns["save_apps"] = _make_box_pair("Save Apps", 92, 30, MATTE_ELEVATED, MATTE_ELEVATED_HOVER, BG_CARD, light, (64, 64, 78, 255), (84, 84, 100, 255), font_size=11, radius=7, bold=True)

    def _build_ui(self) -> None:
        # Single-row unified header (ONE logo inside blended #111114 title bar)
        self.hdr_frame = tk.Frame(self.root, bg=BG_OBSIDIAN)
        self.hdr_frame.pack(fill="x", padx=16, pady=(4, 10))

        self.tabs_left = tk.Frame(self.hdr_frame, bg=BG_OBSIDIAN)
        self.tabs_left.pack(side="left")
        for key in ("control", "vision", "rules", "plans", "help"):
            b = _BoxButton(
                self.tabs_left,
                self._btns[f"tab_{key}_{'on' if key == 'control' else 'off'}"],
                lambda k=key: self._set_active_tab(k),
                bg=BG_OBSIDIAN,
            )
            b.pack(side="left", padx=(0, 4))
            self._tab_btns[key] = b

        self.mini_status_left = tk.Frame(self.hdr_frame, bg=BG_OBSIDIAN)
        self.mini_ext_dot_c = tk.Canvas(self.mini_status_left, width=10, height=10, bg=BG_OBSIDIAN, highlightthickness=0)
        self.mini_ext_dot_c.pack(side="left", padx=(2, 7))
        self._mini_ext_dot = self.mini_ext_dot_c.create_oval(1, 1, 9, 9, fill="#52525b", outline="")
        self.mini_ext_lbl = tk.Label(self.mini_status_left, text="Extension standby", bg=BG_OBSIDIAN, fg=TEXT_MUTED, font=FONT_BODY)
        self.mini_ext_lbl.pack(side="left")

        right = tk.Frame(self.hdr_frame, bg=BG_OBSIDIAN)
        right.pack(side="right")
        self.pin_btn = _BoxButton(
            right,
            self._btns["pin_on" if self._pinned else "pin_off"],
            self._toggle_pin,
            bg=BG_OBSIDIAN,
        )
        self.pin_btn.pack(side="left", padx=(0, 6))
        self.view_toggle_btn = _BoxButton(right, self._btns["view_mini"], self._toggle_view_mode, bg=BG_OBSIDIAN)
        self.view_toggle_btn.pack(side="left")

        self.shimmer_lbl = tk.Label(self.root, image=self._shimmer_bars["free"], bg=BG_OBSIDIAN, bd=0, highlightthickness=0)
        self.shimmer_lbl.pack(fill="x", padx=16, pady=(0, 12))

        # ── MINI VIEW ───────────────────────────────────────────────
        self.mini_frame = tk.Frame(self.root, bg=BG_OBSIDIAN)
        self.mini_card = _RoundedCard(self.mini_frame, fill_hex=BG_CARD, border_hex=BORDER, outer_bg=BG_OBSIDIAN, radius=12, pad_x=16, pad_y=14)
        self.mini_card.pack(fill="x", padx=16, pady=(0, 10))

        m_top = tk.Frame(self.mini_card.body, bg=BG_CARD)
        m_top.pack(fill="x", pady=(0, 10))
        self.m_dot_canvas = tk.Canvas(m_top, width=14, height=14, bg=BG_CARD, highlightthickness=0)
        self.m_dot_canvas.pack(side="left", padx=(0, 8))
        self._m_state_dot = self.m_dot_canvas.create_oval(2, 2, 12, 12, fill=EMERALD, outline="")
        self.m_state_lbl = tk.Label(m_top, text="Protected • Standby", bg=BG_CARD, fg=TEXT_MAIN, font=FONT_SECTION)
        self.m_state_lbl.pack(side="left")
        self.m_tier_badge = tk.Label(m_top, bg=BG_CARD, bd=0, highlightthickness=0)
        tk.Label(m_top, text="F12 stops", bg=BG_CARD, fg=TEXT_DIM, font=FONT_SUB).pack(side="right")

        m_btns = tk.Frame(self.mini_card.body, bg=BG_CARD)
        m_btns.pack(fill="x")
        self.m_arm_btn = _BoxButton(m_btns, self._btns["m_start"], self._toggle_arm, bg=BG_CARD)
        self.m_arm_btn.pack(side="left")
        self.m_stop_btn = _BoxButton(m_btns, self._btns["m_stop_soft"], self._trigger_estop, bg=BG_CARD)
        self.m_stop_btn.pack(side="right")

        m_foot = tk.Frame(self.mini_frame, bg=BG_OBSIDIAN)
        m_foot.pack(fill="x", padx=16, pady=(0, 10))
        _BoxButton(m_foot, self._btns["m_copy"], self._copy_token, bg=BG_OBSIDIAN).pack(side="left")
        expand_lbl = tk.Label(m_foot, text="Full dashboard", bg=BG_OBSIDIAN, fg=TEXT_MUTED, font=FONT_SUB, cursor="hand2")
        expand_lbl.pack(side="right")
        expand_lbl.bind("<Button-1>", lambda _e: self._set_view_mode("full"))

        # ── FULL TABBED CONTAINER ───────────────────────────────────
        self.full_frame = tk.Frame(self.root, bg=BG_OBSIDIAN)
        self.full_frame.pack(fill="both", expand=True)

        # TAB 1: CONTROL
        ctrl_tab = tk.Frame(self.full_frame, bg=BG_OBSIDIAN)
        self._tab_frames["control"] = ctrl_tab

        self.hero_card = _RoundedCard(ctrl_tab, fill_hex=BG_CARD, border_hex=BORDER, outer_bg=BG_OBSIDIAN, radius=12, pad_x=18, pad_y=16)
        self.hero_card.pack(fill="x", padx=16, pady=(0, 12))

        state_row = tk.Frame(self.hero_card.body, bg=BG_CARD)
        state_row.pack(fill="x", pady=(0, 14))
        self.dot_canvas = tk.Canvas(state_row, width=16, height=16, bg=BG_CARD, highlightthickness=0)
        self.dot_canvas.pack(side="left", padx=(0, 9))
        self._state_dot = self.dot_canvas.create_oval(2, 2, 14, 14, fill=EMERALD, outline="")
        st_text = tk.Frame(state_row, bg=BG_CARD)
        st_text.pack(side="left")
        title_row = tk.Frame(st_text, bg=BG_CARD)
        title_row.pack(anchor="w")
        self.state_title_lbl = tk.Label(title_row, text="Protected • Standby", bg=BG_CARD, fg=TEXT_MAIN, font=FONT_TITLE)
        self.state_title_lbl.pack(side="left")
        self.hero_tier_badge = tk.Label(title_row, bg=BG_CARD, bd=0, highlightthickness=0)
        tk.Label(st_text, text="F12 or top-left corner stops instantly", bg=BG_CARD, fg=TEXT_DIM, font=FONT_SUB).pack(anchor="w")

        self.ext_status_lbl = tk.Label(state_row, text="● Waiting", bg=BG_CARD, fg=TEXT_DIM, font=FONT_SUB)
        self.ext_status_lbl.pack(side="right", anchor="n", pady=(4, 0))

        btn_row = tk.Frame(self.hero_card.body, bg=BG_CARD)
        btn_row.pack(fill="x", pady=(0, 9))
        self.arm_btn = _BoxButton(btn_row, self._btns["start"], self._toggle_arm, bg=BG_CARD)
        self.arm_btn.pack(side="left")
        self.stop_btn = _BoxButton(btn_row, self._btns["stop_soft"], self._trigger_estop, bg=BG_CARD)
        self.stop_btn.pack(side="right")

        # Small Auto-Start toggle right below Start Control
        auto_row = tk.Frame(self.hero_card.body, bg=BG_CARD)
        auto_row.pack(fill="x", pady=(0, 12))
        tk.Label(auto_row, text="Auto-start when AI prompts", bg=BG_CARD, fg=TEXT_DIM, font=FONT_SUB).pack(side="left")
        self.autostart_btn = _BoxButton(
            auto_row,
            self._btns["autostart_on" if self.safety.auto_start_on_prompt else "autostart_off"],
            self._toggle_auto_start,
            bg=BG_CARD,
        )
        self.autostart_btn.pack(side="right")

        tk.Label(self.hero_card.body, text="Protection Mode", bg=BG_CARD, fg=TEXT_MUTED, font=FONT_SUB).pack(anchor="w", pady=(0, 6))
        seg_track = _RoundedCard(self.hero_card.body, fill_hex=BG_CARD_ALT, border_hex=BORDER_SUBTLE, outer_bg=BG_CARD, radius=9, pad_x=4, pad_y=4)
        seg_track.pack(fill="x", pady=(0, 8))
        seg_row = tk.Frame(seg_track.body, bg=BG_CARD_ALT)
        seg_row.pack(fill="x")
        for key, _lbl, _desc in MODE_SEGMENTS:
            sb = _BoxButton(
                seg_row,
                self._btns[f"seg_{key}_{'on' if key == self.safety.safety_mode else 'off'}"],
                lambda m=key: self.safety.set_safety_mode(m, source="gui"),
                bg=BG_CARD_ALT,
            )
            sb.pack(side="left", expand=True)
            self._seg_btns[key] = sb

        self.mode_desc_lbl = tk.Label(
            self.hero_card.body,
            text=MODE_DESC.get(self.safety.safety_mode, MODE_DESC["confirm_risky"]),
            bg=BG_CARD,
            fg=TEXT_DIM,
            font=FONT_SUB,
        )
        self.mode_desc_lbl.pack(anchor="w")

        # 1-Click "Allow Control?" Prompt Card (dynamic when AI prompts while disarmed)
        self.arm_prompt_card = _RoundedCard(ctrl_tab, fill_hex="#201a0a", border_hex="#854d0e", outer_bg=BG_OBSIDIAN, radius=10, pad_x=14, pad_y=10)
        ap_row = tk.Frame(self.arm_prompt_card.body, bg="#201a0a")
        ap_row.pack(fill="x")
        self.arm_prompt_lbl = tk.Label(ap_row, text="AI wants to start control", bg="#201a0a", fg="#fde047", font=FONT_SUB, anchor="w")
        self.arm_prompt_lbl.pack(side="left", fill="x", expand=True)
        _BoxButton(ap_row, self._btns["arm_ignore"], self._dismiss_arm_prompt, bg="#201a0a").pack(side="right")
        _BoxButton(ap_row, self._btns["arm_allow"], self._accept_arm_prompt, bg="#201a0a").pack(side="right", padx=(0, 6))

        # Pending Approval Card (dynamic)
        self.approval_card = _RoundedCard(ctrl_tab, fill_hex="#201a0a", border_hex="#854d0e", outer_bg=BG_OBSIDIAN, radius=12, pad_x=18, pad_y=14)
        tk.Label(self.approval_card.body, text="Action Awaiting Approval", bg="#201a0a", fg="#fde047", font=FONT_SECTION).pack(anchor="w", pady=(0, 4))
        self.approval_detail = tk.Label(self.approval_card.body, text="", bg="#201a0a", fg="#fef9c3", font=FONT_MONO_SM, justify="left", wraplength=404)
        self.approval_detail.pack(anchor="w", pady=(0, 10))
        ab_row = tk.Frame(self.approval_card.body, bg="#201a0a")
        ab_row.pack(fill="x")
        _BoxButton(ab_row, self._btns["approve"], lambda: self._decide_approval(True, False), bg="#201a0a").pack(side="left")
        _BoxButton(ab_row, self._btns["deny"], lambda: self._decide_approval(False, True), bg="#201a0a").pack(side="right")

        # Pro / Studio Multi-AI Workspace Card (visible only in PRO or STUDIO themes)
        self.pro_bar_card = _RoundedCard(ctrl_tab, fill_hex=BG_CARD, border_hex="#523e12", outer_bg=BG_OBSIDIAN, radius=12, pad_x=18, pad_y=12)
        pb_top = tk.Frame(self.pro_bar_card.body, bg=BG_CARD)
        pb_top.pack(fill="x", pady=(0, 9))
        self.pro_bar_title = tk.Label(pb_top, text="Pro Multi-AI Workspace", bg=BG_CARD, fg=TEXT_MAIN, font=FONT_SECTION)
        self.pro_bar_title.pack(side="left")
        self.slot_rack = tk.Frame(pb_top, bg=BG_CARD)
        self.slot_rack.pack(side="right")
        self._worker_slot_labels: list[tk.Label] = []
        for idx in range(5):
            sl = tk.Label(
                self.slot_rack,
                text=str(idx + 1),
                bg="#202028",
                fg="#6e6e7d",
                font=FONT_MONO_SM,
                width=2,
                pady=1,
            )
            sl.pack(side="left", padx=(4, 0))
            self._worker_slot_labels.append(sl)

        pb_btns = tk.Frame(self.pro_bar_card.body, bg=BG_CARD)
        pb_btns.pack(fill="x")
        _BoxButton(pb_btns, self._btns["clear_cursors"], self._action_clear_cursors, bg=BG_CARD).pack(side="left")
        _BoxButton(pb_btns, self._btns["disconnect_all"], self._action_disconnect_all, bg=BG_CARD).pack(side="left", padx=(7, 0))
        self.export_audit_btn = _BoxButton(pb_btns, self._btns["export_audit"], self._action_export_audit, bg=BG_CARD)

        # Connected Clients Card
        self.clients_card = _RoundedCard(ctrl_tab, fill_hex=BG_CARD, border_hex=BORDER, outer_bg=BG_OBSIDIAN, radius=12, pad_x=18, pad_y=13)
        self.clients_card.pack(fill="x", padx=16, pady=(0, 12))
        cl_top = tk.Frame(self.clients_card.body, bg=BG_CARD)
        cl_top.pack(fill="x", pady=(0, 8))
        tk.Label(cl_top, text="Connected Clients", bg=BG_CARD, fg=TEXT_MAIN, font=FONT_SECTION).pack(side="left")
        self.clients_count_lbl = tk.Label(cl_top, text="0 online", bg=BG_CARD, fg=TEXT_DIM, font=FONT_SUB)
        self.clients_count_lbl.pack(side="right")

        self.clients_box = _RoundedCard(self.clients_card.body, fill_hex=BG_CARD_ALT, border_hex=BORDER_SUBTLE, outer_bg=BG_CARD, radius=8, pad_x=10, pad_y=7)
        self.clients_box.pack(fill="x")
        self.clients_list_frame = tk.Frame(self.clients_box.body, bg=BG_CARD_ALT)
        self.clients_list_frame.pack(fill="x")

        # Pairing Card
        self.pair_card = _RoundedCard(ctrl_tab, fill_hex=BG_CARD, border_hex=BORDER, outer_bg=BG_OBSIDIAN, radius=12, pad_x=18, pad_y=15)
        self.pair_card.pack(fill="x", padx=16, pady=(0, 12))

        pr_top = tk.Frame(self.pair_card.body, bg=BG_CARD)
        pr_top.pack(fill="x", pady=(0, 8))
        tk.Label(pr_top, text="Pairing Token", bg=BG_CARD, fg=TEXT_MAIN, font=FONT_SECTION).pack(side="left")
        self.proto_lbl = tk.Label(pr_top, text="Auto-launch ready", bg=BG_CARD, fg=EMERALD, font=FONT_SUB)
        self.proto_lbl.pack(side="right")

        tok_row = tk.Frame(self.pair_card.body, bg=BG_CARD)
        tok_row.pack(fill="x", pady=(0, 10))
        _BoxButton(tok_row, self._btns["copy_tok"], self._copy_token, bg=BG_CARD).pack(side="right")
        _BoxButton(tok_row, self._btns["show_tok"], self._toggle_show_token, bg=BG_CARD).pack(side="right", padx=(0, 7))
        tok_wrap = _RoundedCard(tok_row, fill_hex=BG_CARD_ALT, border_hex=BORDER_SUBTLE, outer_bg=BG_CARD, radius=8, pad_x=12, pad_y=5)
        tok_wrap.configure(width=180, height=34)
        tok_wrap.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.token_var = tk.StringVar(value=self._masked_token())
        tk.Entry(
            tok_wrap.body,
            textvariable=self.token_var,
            bg=BG_CARD_ALT,
            fg="#e4e4e7",
            readonlybackground=BG_CARD_ALT,
            state="readonly",
            relief="flat",
            bd=0,
            highlightthickness=0,
            font=FONT_MONO,
        ).pack(fill="x", ipady=2)

        pr_bot = tk.Frame(self.pair_card.body, bg=BG_CARD)
        pr_bot.pack(fill="x")
        _BoxButton(pr_bot, self._btns["launch"], self._install_protocol, bg=BG_CARD).pack(side="left")
        _BoxButton(pr_bot, self._btns["quick_ai"], lambda: self._copy_ai_prompt(from_help=False), bg=BG_CARD).pack(side="right")

        # Footer
        footer = tk.Frame(ctrl_tab, bg=BG_OBSIDIAN)
        footer.pack(fill="x", padx=16, pady=(0, 14))
        _BoxButton(footer, self._btns["support"], self._open_supporters_dialog, bg=BG_OBSIDIAN).pack(side="left")
        _BoxButton(footer, self._btns["custom_tool"], self._open_custom_tool_dialog, bg=BG_OBSIDIAN).pack(side="right")

        # TAB 2: VISION & ACTIVITY
        vis_tab = tk.Frame(self.full_frame, bg=BG_OBSIDIAN)
        self._tab_frames["vision"] = vis_tab

        prev_card = _RoundedCard(vis_tab, fill_hex=BG_CARD, border_hex=BORDER, outer_bg=BG_OBSIDIAN, radius=12, pad_x=16, pad_y=14)
        prev_card.pack(fill="x", padx=16, pady=(0, 12))
        ph = tk.Frame(prev_card.body, bg=BG_CARD)
        ph.pack(fill="x", pady=(0, 9))
        tk.Label(ph, text="Screen Vision", bg=BG_CARD, fg=TEXT_MAIN, font=FONT_SECTION).pack(side="left")
        _BoxButton(ph, self._btns["capture"], self._test_capture_preview, bg=BG_CARD).pack(side="right")

        vp_wrap = _RoundedCard(prev_card.body, fill_hex=BG_CARD_ALT, border_hex=BORDER_SUBTLE, outer_bg=BG_CARD, radius=8, pad_x=4, pad_y=4)
        vp_wrap.pack(fill="x", pady=(0, 7))
        self.preview_canvas = tk.Canvas(vp_wrap.body, width=404, height=227, bg=BG_CARD_ALT, highlightthickness=0, bd=0)
        self.preview_canvas.pack()
        self.preview_canvas.create_text(
            202, 113, text="Click Capture to inspect the 0–1000 grid\nand red Last-Click Crosshair", fill=TEXT_DIM, font=FONT_BODY, justify="center"
        )
        self.telemetry_lbl = tk.Label(prev_card.body, text="0–1000 grid  •  Last click: —", bg=BG_CARD, fg=TEXT_DIM, font=FONT_SUB)
        self.telemetry_lbl.pack(anchor="w")

        log_card = _RoundedCard(vis_tab, fill_hex=BG_CARD, border_hex=BORDER, outer_bg=BG_OBSIDIAN, radius=12, pad_x=16, pad_y=14)
        log_card.pack(fill="x", padx=16, pady=(0, 14))
        tk.Label(log_card.body, text="Activity Log", bg=BG_CARD, fg=TEXT_MAIN, font=FONT_SECTION).pack(anchor="w", pady=(0, 7))
        log_wrap = _RoundedCard(log_card.body, fill_hex=BG_CARD_ALT, border_hex=BORDER_SUBTLE, outer_bg=BG_CARD, radius=8, pad_x=12, pad_y=9)
        log_wrap.pack(fill="x")
        self.log_label = tk.Label(log_wrap.body, text="No events yet.", bg=BG_CARD_ALT, fg=TEXT_MUTED, font=FONT_MONO_SM, justify="left", anchor="nw")
        self.log_label.pack(fill="x", anchor="w")

        # TAB 3: RULES (AI Speed, Cost, Guidelines & Protected Apps)
        rules_tab = tk.Frame(self.full_frame, bg=BG_OBSIDIAN)
        self._tab_frames["rules"] = rules_tab

        vis_card = _RoundedCard(rules_tab, fill_hex=BG_CARD, border_hex=BORDER, outer_bg=BG_OBSIDIAN, radius=12, pad_x=18, pad_y=14)
        vis_card.pack(fill="x", padx=16, pady=(0, 12))
        tk.Label(vis_card.body, text="AI Speed & Cost", bg=BG_CARD, fg=TEXT_MAIN, font=FONT_SECTION).pack(anchor="w", pady=(0, 6))
        vtrack = _RoundedCard(vis_card.body, fill_hex=BG_CARD_ALT, border_hex=BORDER_SUBTLE, outer_bg=BG_CARD, radius=9, pad_x=4, pad_y=4)
        vtrack.pack(fill="x", pady=(0, 7))
        vrow = tk.Frame(vtrack.body, bg=BG_CARD_ALT)
        vrow.pack(fill="x")
        for vkey in ("eco", "balanced", "crisp"):
            vb = _BoxButton(
                vrow,
                self._btns[f"vis_{vkey}_{'on' if vkey == self.safety.vision_preset else 'off'}"],
                lambda k=vkey: self.safety.set_vision_preset(k, source="gui"),
                bg=BG_CARD_ALT,
            )
            vb.pack(side="left", expand=True)
            self._vis_btns[vkey] = vb
        self.vis_desc_lbl = tk.Label(
            vis_card.body,
            text=VISION_PRESETS.get(self.safety.vision_preset, VISION_PRESETS["eco"])["desc"],
            bg=BG_CARD,
            fg=TEXT_DIM,
            font=FONT_SUB,
        )
        self.vis_desc_lbl.pack(anchor="w")
        tk.Frame(vis_card.body, bg=HAIRLINE, height=1).pack(fill="x", pady=(9, 8))
        turbo_row = tk.Frame(vis_card.body, bg=BG_CARD)
        turbo_row.pack(fill="x")
        tk.Label(turbo_row, text="Pro Turbo Speed (80ms batch cadence)", bg=BG_CARD, fg=TEXT_MUTED, font=FONT_SUB).pack(side="left")
        self.turbo_btn = _BoxButton(turbo_row, self._btns["turbo_locked"], self._toggle_turbo_mode, bg=BG_CARD)
        self.turbo_btn.pack(side="right")

        guide_card = _RoundedCard(rules_tab, fill_hex=BG_CARD, border_hex=BORDER, outer_bg=BG_OBSIDIAN, radius=12, pad_x=18, pad_y=14)
        guide_card.pack(fill="x", padx=16, pady=(0, 12))
        tk.Label(guide_card.body, text="AI Guidelines", bg=BG_CARD, fg=TEXT_MAIN, font=FONT_SECTION).pack(anchor="w", pady=(0, 3))
        tk.Label(
            guide_card.body,
            text="Included automatically when you click Copy AI Prompt (saves tokens & avoids mistakes).",
            bg=BG_CARD,
            fg=TEXT_MUTED,
            font=FONT_SUB,
            justify="left",
            wraplength=408,
        ).pack(anchor="w", pady=(0, 8))
        g_wrap = _RoundedCard(guide_card.body, fill_hex=BG_CARD_ALT, border_hex=BORDER_SUBTLE, outer_bg=BG_CARD, radius=8, pad_x=10, pad_y=8)
        g_wrap.pack(fill="x", pady=(0, 9))
        self.guidelines_text = tk.Text(
            g_wrap.body,
            height=7,
            bg=BG_CARD_ALT,
            fg="#e4e4e7",
            insertbackground=ACCENT_YELLOW,
            relief="flat",
            bd=0,
            highlightthickness=0,
            wrap="word",
            font=FONT_MONO_SM,
        )
        self.guidelines_text.insert("1.0", self.safety.ai_guidelines)
        self.guidelines_text.pack(fill="x")
        g_btns = tk.Frame(guide_card.body, bg=BG_CARD)
        g_btns.pack(fill="x")
        _BoxButton(g_btns, self._btns["save_rules"], self._save_ai_rules, bg=BG_CARD).pack(side="left")
        _BoxButton(g_btns, self._btns["reset_rules"], self._reset_ai_rules, bg=BG_CARD).pack(side="left", padx=(8, 0))
        self.rules_saved_lbl = tk.Label(g_btns, text="", bg=BG_CARD, fg=EMERALD, font=FONT_SUB)
        self.rules_saved_lbl.pack(side="right")

        apps_card = _RoundedCard(rules_tab, fill_hex=BG_CARD, border_hex=BORDER, outer_bg=BG_OBSIDIAN, radius=12, pad_x=18, pad_y=13)
        apps_card.pack(fill="x", padx=16, pady=(0, 14))
        tk.Label(apps_card.body, text="Protected Apps (Never Touch)", bg=BG_CARD, fg=TEXT_MAIN, font=FONT_SECTION).pack(anchor="w", pady=(0, 4))
        tk.Label(apps_card.body, text="Comma-separated window title keywords blocked from AI vision & clicks.", bg=BG_CARD, fg=TEXT_DIM, font=FONT_SUB).pack(anchor="w", pady=(0, 7))
        a_row = tk.Frame(apps_card.body, bg=BG_CARD)
        a_row.pack(fill="x")
        _BoxButton(a_row, self._btns["save_apps"], self._save_blocked_apps, bg=BG_CARD).pack(side="right")
        a_wrap = _RoundedCard(a_row, fill_hex=BG_CARD_ALT, border_hex=BORDER_SUBTLE, outer_bg=BG_CARD, radius=7, pad_x=10, pad_y=4)
        a_wrap.configure(width=180, height=30)
        a_wrap.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.blocked_apps_var = tk.StringVar(value=", ".join(self.safety.blocked_windows))
        tk.Entry(
            a_wrap.body,
            textvariable=self.blocked_apps_var,
            bg=BG_CARD_ALT,
            fg=TEXT_MAIN,
            insertbackground=ACCENT_YELLOW,
            relief="flat",
            bd=0,
            highlightthickness=0,
            font=FONT_MONO_SM,
        ).pack(fill="x", ipady=2)

        # TAB 4: PLANS (In-App Gumroad Storefront, Paste & Activate, Theme Preview)
        plans_tab = tk.Frame(self.full_frame, bg=BG_OBSIDIAN)
        self._tab_frames["plans"] = plans_tab

        # Product 1: VidaPilot Pro ($10)
        self.prod_pro_card = _RoundedCard(plans_tab, fill_hex=BG_CARD, border_hex="#6b5314", outer_bg=BG_OBSIDIAN, radius=12, pad_x=16, pad_y=12)
        self.prod_pro_card.pack(fill="x", padx=16, pady=(0, 10))
        pp_top = tk.Frame(self.prod_pro_card.body, bg=BG_CARD)
        pp_top.pack(fill="x", pady=(0, 4))
        pp_title_grp = tk.Frame(pp_top, bg=BG_CARD)
        pp_title_grp.pack(side="left")
        tk.Label(pp_title_grp, text="VidaPilot Pro", bg=BG_CARD, fg=TEXT_MAIN, font=FONT_SECTION).pack(side="left")
        tk.Label(pp_title_grp, text="  $10 one-time", bg=BG_CARD, fg=ACCENT_YELLOW, font=FONT_SUB).pack(side="left", pady=(1, 0))
        self.pro_buy_btn = _BoxButton(pp_top, self._btns["buy_pro"], self._open_pro_checkout, bg=BG_CARD)
        self.pro_buy_btn.pack(side="right")
        tk.Label(
            self.prod_pro_card.body,
            text="5 parallel AI workers • Multi-tab cursors • Obsidian Gold UI",
            bg=BG_CARD,
            fg=TEXT_MUTED,
            font=FONT_SUB,
            anchor="w",
        ).pack(anchor="w")

        # Product 2: VidaPilot Studio ($29)
        self.prod_studio_card = _RoundedCard(plans_tab, fill_hex=BG_CARD, border_hex="#2a4a63", outer_bg=BG_OBSIDIAN, radius=12, pad_x=16, pad_y=12)
        self.prod_studio_card.pack(fill="x", padx=16, pady=(0, 10))
        ps_top = tk.Frame(self.prod_studio_card.body, bg=BG_CARD)
        ps_top.pack(fill="x", pady=(0, 4))
        ps_title_grp = tk.Frame(ps_top, bg=BG_CARD)
        ps_title_grp.pack(side="left")
        tk.Label(ps_title_grp, text="VidaPilot Studio", bg=BG_CARD, fg=TEXT_MAIN, font=FONT_SECTION).pack(side="left")
        tk.Label(ps_title_grp, text="  $29 one-time", bg=BG_CARD, fg="#7dd3fc", font=FONT_SUB).pack(side="left", pady=(1, 0))
        self.studio_buy_btn = _BoxButton(ps_top, self._btns["buy_studio"], self._open_team_checkout, bg=BG_CARD)
        self.studio_buy_btn.pack(side="right")
        tk.Label(
            self.prod_studio_card.body,
            text="Commercial 5-PC license • Studio Titanium UI • Priority support",
            bg=BG_CARD,
            fg=TEXT_MUTED,
            font=FONT_SUB,
            anchor="w",
        ).pack(anchor="w")

        # Product 3: Support VidaPilot ($50–$5,000)
        self.prod_support_card = _RoundedCard(plans_tab, fill_hex=BG_CARD, border_hex=BORDER, outer_bg=BG_OBSIDIAN, radius=12, pad_x=16, pad_y=12)
        self.prod_support_card.pack(fill="x", padx=16, pady=(0, 12))
        sp_top = tk.Frame(self.prod_support_card.body, bg=BG_CARD)
        sp_top.pack(fill="x", pady=(0, 4))
        sp_title_grp = tk.Frame(sp_top, bg=BG_CARD)
        sp_title_grp.pack(side="left")
        tk.Label(sp_title_grp, text="Support VidaPilot", bg=BG_CARD, fg=TEXT_MAIN, font=FONT_SECTION).pack(side="left")
        tk.Label(sp_title_grp, text="  $50–$5,000", bg=BG_CARD, fg=TEXT_DIM, font=FONT_SUB).pack(side="left", pady=(1, 0))
        _BoxButton(sp_top, self._btns["buy_support"], self._open_support_link, bg=BG_CARD).pack(side="right")
        _BoxButton(sp_top, self._btns["supporters_btn"], self._open_supporters_dialog, bg=BG_CARD).pack(side="right", padx=(0, 6))
        tk.Label(
            self.prod_support_card.body,
            text="Tip the creator & keep Full OS AI control 100% Free Forever.",
            bg=BG_CARD,
            fg=TEXT_MUTED,
            font=FONT_SUB,
            anchor="w",
        ).pack(anchor="w")

        # Card 4: License Key & Cosmetic Theme Preview
        self.license_card = _RoundedCard(plans_tab, fill_hex=BG_CARD, border_hex=BORDER, outer_bg=BG_OBSIDIAN, radius=12, pad_x=16, pad_y=13)
        self.license_card.pack(fill="x", padx=16, pady=(0, 14))
        pl_top = tk.Frame(self.license_card.body, bg=BG_CARD)
        pl_top.pack(fill="x", pady=(0, 8))
        tk.Label(pl_top, text="License Key", bg=BG_CARD, fg=TEXT_MAIN, font=FONT_SECTION).pack(side="left")
        self.plan_badge_lbl = tk.Label(pl_top, text="Free • 1 AI (Full OS Free)", bg=BG_CARD, fg=EMERALD, font=FONT_SUB)
        self.plan_badge_lbl.pack(side="right")

        self.license_free_row = tk.Frame(self.license_card.body, bg=BG_CARD)
        self.license_free_row.pack(fill="x")
        _BoxButton(self.license_free_row, self._btns["paste_activate"], self._paste_and_activate_license, bg=BG_CARD).pack(side="right")
        _BoxButton(self.license_free_row, self._btns["activate_key"], self._activate_license_key, bg=BG_CARD).pack(side="right", padx=(0, 6))
        key_wrap = _RoundedCard(self.license_free_row, fill_hex=BG_CARD_ALT, border_hex=BORDER_SUBTLE, outer_bg=BG_CARD, radius=7, pad_x=10, pad_y=4)
        key_wrap.configure(width=140, height=30)
        key_wrap.pack(side="left", fill="x", expand=True, padx=(0, 6))
        self.license_key_var = tk.StringVar()
        tk.Entry(
            key_wrap.body,
            textvariable=self.license_key_var,
            bg=BG_CARD_ALT,
            fg=TEXT_MAIN,
            insertbackground=ACCENT_YELLOW,
            relief="flat",
            bd=0,
            highlightthickness=0,
            font=FONT_MONO_SM,
        ).pack(fill="x", ipady=2)

        self.license_pro_row = tk.Frame(self.license_card.body, bg=BG_CARD)
        self.license_key_active_lbl = tk.Label(self.license_pro_row, text="", bg=BG_CARD, fg=TEXT_MUTED, font=FONT_MONO_SM)
        self.license_key_active_lbl.pack(side="left")
        _BoxButton(self.license_pro_row, self._btns["deactivate_pro"], self._deactivate_license_key, bg=BG_CARD).pack(side="right")

        tk.Frame(self.license_card.body, bg=HAIRLINE, height=1).pack(fill="x", pady=(10, 9))
        prev_row = tk.Frame(self.license_card.body, bg=BG_CARD)
        prev_row.pack(fill="x")
        tk.Label(prev_row, text="Preview UI:", bg=BG_CARD, fg=TEXT_DIM, font=FONT_SUB).pack(side="left", padx=(0, 8))
        for pkey in ("free", "pro", "team"):
            pb = _BoxButton(
                prev_row,
                self._btns[f"prev_{pkey}_{'on' if pkey == 'free' else 'off'}"],
                lambda k=pkey: self._set_preview_theme(k),
                bg=BG_CARD,
            )
            pb.pack(side="left", padx=(0, 5))
            self._prev_btns[pkey] = pb
        self.preview_note_lbl = tk.Label(prev_row, text="", bg=BG_CARD, fg=TEXT_DIM, font=FONT_SUB)
        self.preview_note_lbl.pack(side="right")

        # TAB 5: HELP ("Tell Your AI to Use VidaPilot")
        help_tab = tk.Frame(self.full_frame, bg=BG_OBSIDIAN)
        self._tab_frames["help"] = help_tab

        ai_card = _RoundedCard(help_tab, fill_hex=BG_CARD, border_hex=BORDER, outer_bg=BG_OBSIDIAN, radius=12, pad_x=18, pad_y=15)
        ai_card.pack(fill="x", padx=16, pady=(0, 12))
        tk.Label(ai_card.body, text="Tell Your AI to Use VidaPilot", bg=BG_CARD, fg=TEXT_MAIN, font=FONT_SECTION).pack(anchor="w", pady=(0, 4))
        tk.Label(
            ai_card.body,
            text="Paste this into ChatGPT, Gemini, or Claude so it knows how to safely click, type, and see your screen.",
            bg=BG_CARD,
            fg=TEXT_MUTED,
            font=FONT_BODY,
            justify="left",
            wraplength=408,
        ).pack(anchor="w", pady=(0, 10))
        preview_box = _RoundedCard(ai_card.body, fill_hex=BG_CARD_ALT, border_hex=BORDER_SUBTLE, outer_bg=BG_CARD, radius=8, pad_x=12, pad_y=9)
        preview_box.pack(fill="x", pady=(0, 10))
        tk.Label(
            preview_box.body,
            text='"You are connected to my PC through VidaPilot.\nEmit ONE <ai_pc_action> JSON step at a time..."',
            bg=BG_CARD_ALT,
            fg="#e4e4e7",
            font=FONT_MONO_SM,
            justify="left",
        ).pack(anchor="w")
        self.copy_ai_btn = _BoxButton(ai_card.body, self._btns["copy_ai_lg"], lambda: self._copy_ai_prompt(from_help=True), bg=BG_CARD)
        self.copy_ai_btn.pack(fill="x")

        mcp_card = _RoundedCard(help_tab, fill_hex=BG_CARD, border_hex=BORDER, outer_bg=BG_OBSIDIAN, radius=12, pad_x=18, pad_y=14)
        mcp_card.pack(fill="x", padx=16, pady=(0, 12))
        tk.Label(mcp_card.body, text="Connect Coding & Desktop AIs (MCP)", bg=BG_CARD, fg=TEXT_MAIN, font=FONT_SECTION).pack(anchor="w", pady=(0, 4))
        tk.Label(
            mcp_card.body,
            text="Works with Antigravity, Cursor, Claude Desktop & Gemini CLI.",
            bg=BG_CARD,
            fg=TEXT_MUTED,
            font=FONT_SUB,
        ).pack(anchor="w", pady=(0, 10))
        self.copy_mcp_btn = _BoxButton(mcp_card.body, self._btns["copy_mcp"], self._copy_mcp_config, bg=BG_CARD)
        self.copy_mcp_btn.pack(fill="x")

        sc_card = _RoundedCard(help_tab, fill_hex=BG_CARD, border_hex=BORDER, outer_bg=BG_OBSIDIAN, radius=12, pad_x=18, pad_y=13)
        sc_card.pack(fill="x", padx=16, pady=(0, 14))
        tk.Label(sc_card.body, text="Safety Shortcuts", bg=BG_CARD, fg=TEXT_MAIN, font=FONT_SECTION).pack(anchor="w", pady=(0, 7))
        for keycap, desc in (
            ("F12", "Instant emergency stop & disarm"),
            ("Ctrl + Alt + S", "Backup keyboard stop shortcut"),
            ("Top-Left (0, 0)", "Slam mouse to corner failsafe"),
        ):
            r = tk.Frame(sc_card.body, bg=BG_CARD)
            r.pack(fill="x", pady=3)
            tk.Label(r, text=keycap, bg="#22222b", fg="#f4f4f6", font=FONT_MONO_SM, padx=8, pady=3).pack(side="left")
            tk.Label(r, text=desc, bg=BG_CARD, fg=TEXT_MUTED, font=FONT_SUB).pack(side="right")

        self._set_active_tab("control")

    # ------------------------------------------------------------------
    # Tab & View Switching
    # ------------------------------------------------------------------
    def _set_active_tab(self, tab_name: str) -> None:
        self._active_tab = tab_name
        theme = TIER_THEMES.get(self._active_theme_key, TIER_THEMES["free"])
        tab_suffix = theme.get("tab_suffix", "")
        for key, frame in self._tab_frames.items():
            if key == tab_name:
                frame.pack(fill="both", expand=True)
                self._tab_btns[key].set_photos(self._btns[f"tab_{key}_on{tab_suffix}"])
            else:
                frame.pack_forget()
                self._tab_btns[key].set_photos(self._btns[f"tab_{key}_off"])

        if self._view_mode == "full":
            if tab_name == "control":
                self._sync_control_window_height()
            else:
                heights = {"vision": 600, "rules": 652, "plans": 480, "help": 572}
                self._set_locked_size(self.root, 480, heights.get(tab_name, 600))
            self._apply_current_dwm()

    def _sync_control_window_height(self) -> None:
        if self._view_mode != "full" or self._active_tab != "control":
            return
        n = len(self._clients)
        rows = max(1, min(n, 3))
        extra = (rows - 1) * 48 + (20 if n > 3 else 0)
        pro_bar_extra = 96 if self.pro_bar_card.winfo_manager() == "pack" else 0
        approval_extra = 124 if self.approval_card.winfo_manager() == "pack" else 0
        prompt_extra = 60 if self.arm_prompt_card.winfo_manager() == "pack" else 0
        self._set_locked_size(self.root, 480, 678 + extra + pro_bar_extra + approval_extra + prompt_extra)

    def _update_conn_badges(self) -> None:
        count = len(self._clients)
        if count > 0:
            self.ext_status_lbl.config(text=f"● {count} connected", fg=EMERALD)
            self.mini_ext_dot_c.itemconfig(self._mini_ext_dot, fill=EMERALD)
            self.mini_ext_lbl.config(text=f"{count} connected")
        else:
            connected = bool(self.server.extension_connected)
            self.ext_status_lbl.config(text="● Connected" if connected else "● Waiting", fg=EMERALD if connected else TEXT_DIM)
            self.mini_ext_dot_c.itemconfig(self._mini_ext_dot, fill=EMERALD if connected else "#52525b")
            self.mini_ext_lbl.config(text="Connected" if connected else "Extension standby")

    def set_connected_clients(self, clients: list[dict]) -> None:
        snapshot = [dict(c) for c in clients]
        self.root.after(0, lambda: self._render_clients(snapshot))

    def _disconnect_client(self, client_id: str) -> None:
        self.server.disconnect_client(client_id)
        self._render_clients(self.server.get_connected_clients())

    def _update_clients_count_label(self) -> None:
        theme_key, _ = self._effective_theme()
        ai_count = sum(1 for c in self._clients if c.get("kind") == "ai")
        if theme_key == "pro":
            self.clients_count_lbl.config(
                text=f"{ai_count} / 5 Parallel AIs",
                fg=ACCENT_YELLOW if ai_count > 0 else "#d4b144",
            )
        elif theme_key == "team":
            self.clients_count_lbl.config(
                text=f"{ai_count} / 5 AIs • Commercial",
                fg="#7dd3fc",
            )
        else:
            if not self._clients:
                self.clients_count_lbl.config(text="0 online", fg=TEXT_DIM)
            else:
                self.clients_count_lbl.config(text=f"{len(self._clients)} connected", fg=EMERALD)

        for idx, sl in enumerate(self._worker_slot_labels):
            if idx < ai_count:
                sl.config(bg=WORKER_SLOT_COLORS[idx], fg="#09090b")
            else:
                sl.config(bg="#202028", fg="#6e6e7d")

    def _render_clients(self, clients: list[dict]) -> None:
        sig = tuple((c.get("id", ""), c.get("name", ""), c.get("kind", ""), c.get("detail", ""), c.get("connected_at", "")) for c in clients)
        self._clients = list(clients)
        self._update_conn_badges()
        self._update_clients_count_label()
        if sig == self._clients_sig:
            return
        self._clients_sig = sig

        for child in self.clients_list_frame.winfo_children():
            child.destroy()

        if not clients:
            empty_row = tk.Frame(self.clients_list_frame, bg=BG_CARD_ALT)
            empty_row.pack(fill="x", pady=4)
            tk.Label(empty_row, text="No active connections", bg=BG_CARD_ALT, fg=TEXT_DIM, font=FONT_SUB).pack(side="left")
            tk.Label(empty_row, text="Waiting for extension or AI", bg=BG_CARD_ALT, fg=TEXT_DIM, font=FONT_SUB).pack(side="right")
        else:
            for idx, c in enumerate(clients[:3]):
                if idx > 0:
                    tk.Frame(self.clients_list_frame, bg=HAIRLINE, height=1).pack(fill="x", pady=4)
                row = tk.Frame(self.clients_list_frame, bg=BG_CARD_ALT)
                row.pack(fill="x", pady=1)

                dot_color = EMERALD if c.get("kind") == "extension" else ACCENT_YELLOW
                dc = tk.Canvas(row, width=10, height=10, bg=BG_CARD_ALT, highlightthickness=0)
                dc.pack(side="left", padx=(0, 8))
                dc.create_oval(1, 1, 9, 9, fill=dot_color, outline="")

                info = tk.Frame(row, bg=BG_CARD_ALT)
                info.pack(side="left", fill="x", expand=True)
                tk.Label(info, text=str(c.get("name", "Client")), bg=BG_CARD_ALT, fg=TEXT_MAIN, font=FONT_BODY, anchor="w").pack(anchor="w")
                detail = str(c.get("detail", ""))
                ts = str(c.get("connected_at", ""))
                meta_txt = f"{detail}  •  {ts}" if detail and ts else (detail or ts)
                tk.Label(info, text=meta_txt, bg=BG_CARD_ALT, fg=TEXT_DIM, font=FONT_SUB, anchor="w").pack(anchor="w")

                cid = str(c.get("id", ""))
                _BoxButton(row, self._btns["disconnect"], lambda _cid=cid: self._disconnect_client(_cid), bg=BG_CARD_ALT).pack(side="right", padx=(8, 0))

            if len(clients) > 3:
                tk.Label(
                    self.clients_list_frame,
                    text=f"+{len(clients) - 3} more connected",
                    bg=BG_CARD_ALT,
                    fg=TEXT_DIM,
                    font=FONT_SUB,
                ).pack(anchor="w", pady=(5, 0))

        self._sync_control_window_height()

    def _toggle_pin(self) -> None:
        self._pinned = not self._pinned
        self.root.attributes("-topmost", self._pinned)
        self.pin_btn.set_photos(self._btns["pin_on" if self._pinned else "pin_off"])
        self.safety.set_ui_prefs(pinned=self._pinned, source="gui")

    def _toggle_view_mode(self) -> None:
        self._set_view_mode("mini" if self._view_mode == "full" else "full")

    def _set_view_mode(self, mode: str, persist: bool = True) -> None:
        if mode == self._view_mode:
            return
        self._view_mode = mode
        if mode == "mini":
            self.full_frame.pack_forget()
            self.tabs_left.pack_forget()
            self.mini_status_left.pack(side="left")
            self.mini_frame.pack(fill="x")
            self.view_toggle_btn.set_photos(self._btns["view_full"])
            self._set_locked_size(self.root, 404, 198)
        else:
            self.mini_frame.pack_forget()
            self.mini_status_left.pack_forget()
            self.tabs_left.pack(side="left")
            self.full_frame.pack(fill="both", expand=True)
            self.view_toggle_btn.set_photos(self._btns["view_mini"])
            self._set_active_tab(self._active_tab)
        if persist:
            self.safety.set_ui_prefs(view_mode=mode, source="gui")
        self._apply_current_dwm()

    # ------------------------------------------------------------------
    # Clipboard Helpers
    # ------------------------------------------------------------------
    def _copy_ai_prompt(self, from_help: bool = True) -> None:
        full_prompt = f"{UNIVERSAL_AI_PROMPT}\n\nCustom Guidelines:\n{self.safety.ai_guidelines}"
        self.root.clipboard_clear()
        self.root.clipboard_append(full_prompt)
        self.safety.log_event("gui", "copy_ai_prompt", "clipboard", "ok", "Copied prompt")
        if from_help:
            self.copy_ai_btn.set_photos(self._btns["copy_ai_ok"])
            self.root.after(1700, lambda: self.copy_ai_btn.set_photos(self._btns["copy_ai_lg"]))
        else:
            messagebox.showinfo("Prompt Copied", "Paste it into ChatGPT, Gemini, or Claude to tell your AI how to use VidaPilot.")

    def _copy_mcp_config(self) -> None:
        if is_frozen():
            cfg = {
                "mcpServers": {
                    "vidapilot": {
                        "command": sys.executable,
                        "args": ["--mcp"],
                    }
                }
            }
        else:
            mcp_path = str(Path(__file__).resolve().parent / "mcp_server.py")
            cfg = {
                "mcpServers": {
                    "vidapilot": {
                        "command": "python",
                        "args": [mcp_path],
                    }
                }
            }
        self.root.clipboard_clear()
        self.root.clipboard_append(json.dumps(cfg, indent=2))
        self.safety.log_event("gui", "copy_mcp_json", "clipboard", "ok", "Copied MCP config")
        self.copy_mcp_btn.set_photos(self._btns["copy_mcp_ok"])
        self.root.after(1700, lambda: self.copy_mcp_btn.set_photos(self._btns["copy_mcp"]))

    # ------------------------------------------------------------------
    # Actions & Handlers
    # ------------------------------------------------------------------
    def _masked_token(self) -> str:
        t = self.safety.token
        return f"{t[:6]}{'•' * max(0, len(t) - 10)}{t[-4:]}"

    def _toggle_show_token(self) -> None:
        self._token_visible = not self._token_visible
        self.token_var.set(self.safety.token if self._token_visible else self._masked_token())

    def _copy_token(self) -> None:
        self.root.clipboard_clear()
        self.root.clipboard_append(self.safety.token)
        self.safety.log_event("gui", "copy_token", "clipboard", "ok", "Token copied")

    def _real_plan_key(self) -> str:
        st = self.license_mgr.get_status()
        if st.get("active"):
            return "team" if st.get("plan") == "team" else "pro"
        return "free"

    def _effective_theme(self) -> Tuple[str, bool]:
        real = self._real_plan_key()
        if self._preview_theme in TIER_THEMES and self._preview_theme != real:
            return (self._preview_theme, True)
        return (real, False)

    def _set_preview_theme(self, theme_key: str) -> None:
        if theme_key not in TIER_THEMES:
            return
        real = self._real_plan_key()
        self._preview_theme = None if theme_key == real else theme_key
        self._apply_tier_theme()

    def _refresh_turbo_button(self) -> None:
        theme_key, is_preview = self._effective_theme()
        if not self.license_mgr.active and not is_preview:
            self.turbo_btn.set_photos(self._btns["turbo_locked"])
        elif is_preview and not self.license_mgr.active:
            self.turbo_btn.set_photos(self._btns["turbo_off"])
        else:
            self.turbo_btn.set_photos(self._btns["turbo_on" if self.safety.turbo_mode else "turbo_off"])

    def _apply_tier_theme(self) -> None:
        theme_key, is_preview = self._effective_theme()
        self._active_theme_key = theme_key
        theme = TIER_THEMES[theme_key]

        title = theme["title"]
        if is_preview:
            title = f"{title} (Preview)"
        self.root.title(title)
        self._apply_window_icon(theme_key)
        self._apply_current_dwm()

        # Header shimmer bar & tier-tinted active nav tab
        self.shimmer_lbl.configure(image=self._shimmer_bars[theme_key])
        tab_suffix = theme.get("tab_suffix", "")
        for key, btn in self._tab_btns.items():
            if key == self._active_tab:
                btn.set_photos(self._btns[f"tab_{key}_on{tab_suffix}"])
            else:
                btn.set_photos(self._btns[f"tab_{key}_off"])

        hero_bdr = theme["hero_armed"] if self._is_armed else theme["hero_idle"]
        self.hero_card.set_border_color(hero_bdr)
        self.clients_card.set_border_color(theme["card_border"])
        self.pair_card.set_border_color(theme["card_border"])
        self.mini_card.set_border_color(hero_bdr)

        if theme["badge"]:
            badge_key = f"{theme_key}_preview" if is_preview else theme_key
            mini_key = f"mini_{theme_key}"
            self.hero_tier_badge.config(image=self._badge_photos[badge_key], bg=BG_CARD)
            if not self.hero_tier_badge.winfo_ismapped():
                self.hero_tier_badge.pack(side="left", padx=(8, 0))
            self.m_tier_badge.config(image=self._badge_photos[mini_key], bg=BG_CARD)
            if not self.m_tier_badge.winfo_ismapped():
                self.m_tier_badge.pack(side="left", padx=(8, 0))
        else:
            self.hero_tier_badge.pack_forget()
            self.m_tier_badge.pack_forget()

        # Show/hide Multi-AI Workspace card on PRO and STUDIO
        if theme_key in ("pro", "team"):
            is_studio = theme_key == "team"
            self.pro_bar_title.config(
                text="Studio Commercial Workspace" if is_studio else "Pro Multi-AI Workspace",
                fg="#bae6fd" if is_studio else "#fef08a",
            )
            self.pro_bar_card.set_border_color("#2b5a7c" if is_studio else "#6e5110")
            if is_studio:
                if not self.export_audit_btn.winfo_ismapped():
                    self.export_audit_btn.pack(side="right")
            else:
                self.export_audit_btn.pack_forget()
            if not self.pro_bar_card.winfo_ismapped():
                self.pro_bar_card.pack(fill="x", padx=16, pady=(0, 12), before=self.clients_card)
        else:
            if self.pro_bar_card.winfo_ismapped():
                self.pro_bar_card.pack_forget()

        if not self._is_armed:
            self.arm_btn.set_photos(self._btns[theme["start_key"]])
            self.m_arm_btn.set_photos(self._btns[theme["m_start_key"]])

        for pkey, pb in self._prev_btns.items():
            pb.set_photos(self._btns[f"prev_{pkey}_{'on' if pkey == theme_key else 'off'}"])
        self.preview_note_lbl.config(
            text="Preview only" if is_preview else "",
            fg=theme["badge_fg"] if is_preview else TEXT_DIM,
        )
        self._refresh_turbo_button()
        self._update_clients_count_label()
        self._sync_control_window_height()

    def _require_real_license_for_action(self, feature_name: str) -> bool:
        if self.license_mgr.active:
            return True
        messagebox.showinfo(
            "Pro / Studio Feature",
            f"{feature_name} is shown in live preview.\n\n"
            "Activate your VidaPilot Pro ($10) or Studio ($29) key in the Plans tab to unlock it!",
        )
        return False

    def _action_clear_cursors(self) -> None:
        if not self._require_real_license_for_action("Clear All Cursors"):
            return
        sent = self.server.clear_all_browser_cursors()
        if not sent:
            messagebox.showinfo("No Browser Connected", "Connect the Chrome/Edge/Comet extension first.")

    def _action_disconnect_all(self) -> None:
        if not self._require_real_license_for_action("Disconnect All Clients"):
            return
        n = self.server.disconnect_all_clients()
        self._render_clients(self.server.get_connected_clients())
        self.safety.log_event("gui", "disconnect_all", f"{n} clients", "ok", "Disconnected all clients")

    def _action_export_audit(self) -> None:
        if not self._require_real_license_for_action("Export Audit Log"):
            return
        if not self.safety.audit_log_path.exists():
            messagebox.showinfo("No Audit Log Yet", "No actions have been logged yet.")
            return
        dest = filedialog.asksaveasfilename(
            title="Export VidaPilot Audit Log",
            defaultextension=".jsonl",
            initialfile="vidapilot_audit_log.jsonl",
            filetypes=[("JSON Lines", "*.jsonl"), ("All Files", "*.*")],
        )
        if not dest:
            return
        shutil.copy2(self.safety.audit_log_path, dest)
        messagebox.showinfo("Audit Log Exported", f"Saved to:\n{dest}")

    def _toggle_turbo_mode(self) -> None:
        if not self._require_real_license_for_action("Turbo 80ms Speed"):
            return
        self.safety.set_turbo_mode(not self.safety.turbo_mode, source="gui")
        self._refresh_turbo_button()

    def notify_license_changed(self) -> None:
        def _sync() -> None:
            self._preview_theme = None
            self._refresh_license_ui()
        self.root.after(0, _sync)

    def _refresh_license_ui(self) -> None:
        st = self.license_mgr.get_status()
        if st.get("active"):
            plan = "team" if st.get("plan") == "team" else "pro"
            badge_fg = "#7dd3fc" if plan == "team" else ACCENT_YELLOW
            self.plan_badge_lbl.config(text=st["label"], fg=badge_fg)
            self.license_free_row.pack_forget()
            self.license_key_active_lbl.config(text=f"Key: {st.get('masked_key', '')}")
            if not self.license_pro_row.winfo_ismapped():
                self.license_pro_row.pack(fill="x")
            self.pro_buy_btn.set_photos(self._btns["plan_active_pro"] if plan == "pro" else self._btns["buy_pro"])
            self.studio_buy_btn.set_photos(self._btns["plan_active_studio"] if plan == "team" else self._btns["buy_studio"])
        else:
            self.plan_badge_lbl.config(text=st["label"], fg=EMERALD)
            self.license_pro_row.pack_forget()
            if not self.license_free_row.winfo_ismapped():
                self.license_free_row.pack(fill="x")
            self.pro_buy_btn.set_photos(self._btns["buy_pro"])
            self.studio_buy_btn.set_photos(self._btns["buy_studio"])
        self._apply_tier_theme()

    def _paste_and_activate_license(self) -> None:
        try:
            clip = self.root.clipboard_get().strip()
        except Exception:
            clip = ""
        if len(clip) < 8:
            messagebox.showinfo("Clipboard Empty", "Copy your Gumroad license key first, then click Paste & Activate.")
            return
        self.license_key_var.set(clip)
        self._activate_license_key()

    def _activate_license_key(self) -> None:
        key = self.license_key_var.get().strip()
        if not key:
            messagebox.showinfo("License Key", "Paste your VidaPilot Pro or Studio key from Gumroad first.")
            return

        def _worker() -> None:
            res = self.license_mgr.activate(key)
            def _done() -> None:
                if res.get("ok"):
                    self._preview_theme = None
                    self.license_key_var.set("")
                    self._refresh_license_ui()
                    lic = res.get("license") or {}
                    is_studio = lic.get("plan") == "team"
                    title = "VidaPilot Studio Unlocked" if is_studio else "VidaPilot Pro Unlocked"
                    msg = (
                        "Studio Titanium UI & Commercial 5-PC license are now active!"
                        if is_studio
                        else "Obsidian Gold UI & up to 5 parallel AI workers are now enabled!"
                    )
                    self.safety.log_event("gui", "license_activate", "team" if is_studio else "pro", "ok", title)
                    messagebox.showinfo(title, msg)
                else:
                    messagebox.showerror("Activation Failed", str(res.get("error") or "Invalid license key."))
            self.root.after(0, _done)

        threading.Thread(target=_worker, name="LicenseActivate", daemon=True).start()

    def _deactivate_license_key(self) -> None:
        self._preview_theme = None
        self.license_mgr.deactivate()
        self._refresh_license_ui()
        self.safety.log_event("gui", "license_deactivate", "free", "ok", "Switched back to Free")

    def _open_pro_checkout(self) -> None:
        url = (PRO_CHECKOUT_URL or "").strip()
        if url.startswith("https://"):
            webbrowser.open(url)
            return
        messagebox.showinfo(
            "VidaPilot Pro ($10 one-time)",
            "Set PRO_CHECKOUT_URL in desktop_app/creator_config.py once your Gumroad product link is ready.\n\n"
            "Full OS mouse & keyboard control stays 100% Free Forever!",
        )

    def _open_team_checkout(self) -> None:
        url = (TEAM_CHECKOUT_URL or "").strip()
        if url.startswith("https://"):
            webbrowser.open(url)
            return
        messagebox.showinfo(
            "VidaPilot Studio ($29 one-time)",
            "Set TEAM_CHECKOUT_URL in desktop_app/creator_config.py once your Gumroad product link is ready.",
        )

    def _open_support_link(self) -> None:
        support_url, _ = load_creator_links(self.safety.config)
        if is_placeholder_support_url(support_url):
            messagebox.showinfo("Add Support Link", "Set CREATOR_SUPPORT_URL in desktop_app/creator_config.py")
            return
        webbrowser.open(support_url)

    def _open_supporters_dialog(self) -> None:
        theme = TIER_THEMES.get(self._active_theme_key, TIER_THEMES["free"])
        win = tk.Toplevel(self.root)
        win.title("VidaPilot Supporters")
        self._set_locked_size(win, 424, 384)
        win.configure(bg=BG_OBSIDIAN)
        win.attributes("-topmost", True)
        _, ico_path = self._icon_paths_for_theme(self._active_theme_key)
        if ico_path.exists():
            try:
                win.iconbitmap(str(ico_path))
            except Exception:
                pass
        self._apply_dwm_seamless(win, theme["dwm_border"], theme["dwm_caption"])

        card = _RoundedCard(win, fill_hex=BG_CARD, border_hex=theme["card_border"], outer_bg=BG_OBSIDIAN, radius=12, pad_x=18, pad_y=16)
        card.pack(fill="both", expand=True, padx=16, pady=16)

        hdr_row = tk.Frame(card.body, bg=BG_CARD)
        hdr_row.pack(fill="x", pady=(0, 3))
        tk.Label(hdr_row, text="VidaPilot Supporters", bg=BG_CARD, fg=TEXT_MAIN, font=FONT_TITLE).pack(side="left")
        web_link = tk.Label(hdr_row, text="Website Wall ↗", bg=BG_CARD, fg="#facc15", font=FONT_SUB, cursor="hand2")
        web_link.pack(side="right")
        web_link.bind("<Button-1>", lambda _e: webbrowser.open(WEBSITE_SUPPORTERS_URL))

        tk.Label(card.body, text="Wall of Fame — keeping Full OS AI control 100% Free Forever.", bg=BG_CARD, fg=TEXT_MUTED, font=FONT_SUB).pack(anchor="w", pady=(0, 2))
        sync_lbl = tk.Label(card.body, text="Syncing with jamiidels.github.io/vidapilot...", bg=BG_CARD, fg=TEXT_DIM, font=FONT_SUB)
        sync_lbl.pack(anchor="w", pady=(0, 10))

        content = tk.Frame(card.body, bg=BG_CARD)
        content.pack(fill="both", expand=True)

        def _render_supporters(items: list[dict]) -> None:
            if not win.winfo_exists():
                return
            for ch in content.winfo_children():
                ch.destroy()

            if not items:
                well = _RoundedCard(content, fill_hex=BG_CARD_ALT, border_hex=BORDER_SUBTLE, outer_bg=BG_CARD, radius=10, pad_x=16, pad_y=18)
                well.pack(fill="x", pady=(0, 14))
                # Supersampled smooth sad-face icon
                sad_photo = _make_sad_face_photo(68, bg_hex=BG_CARD_ALT)
                win._sad_photo = sad_photo
                tk.Label(well.body, image=sad_photo, bg=BG_CARD_ALT, bd=0, highlightthickness=0).pack(pady=(0, 8))

                tk.Label(well.body, text="No supporters yet...", bg=BG_CARD_ALT, fg=TEXT_MAIN, font=FONT_SECTION).pack(pady=(0, 3))
                tk.Label(
                    well.body,
                    text="Be the first legend on the VidaPilot Wall of Fame.",
                    bg=BG_CARD_ALT,
                    fg=TEXT_DIM,
                    font=FONT_SUB,
                ).pack()
                btn_row = tk.Frame(content, bg=BG_CARD)
                btn_row.pack()
                _BoxButton(btn_row, self._btns["become_supporter"], self._open_support_link, bg=BG_CARD).pack()
                tk.Label(
                    content,
                    text="Credit is 100% opt-in at checkout — use a handle or stay Anonymous.",
                    bg=BG_CARD,
                    fg=TEXT_DIM,
                    font=FONT_SUB,
                ).pack(pady=(8, 0))
            else:
                well = _RoundedCard(content, fill_hex=BG_CARD_ALT, border_hex=BORDER_SUBTLE, outer_bg=BG_CARD, radius=10, pad_x=12, pad_y=10)
                well.pack(fill="x", pady=(0, 12))
                for idx, s in enumerate(items[:6]):
                    if idx > 0:
                        tk.Frame(well.body, bg=HAIRLINE, height=1).pack(fill="x", pady=4)
                    r = tk.Frame(well.body, bg=BG_CARD_ALT)
                    r.pack(fill="x", pady=1)
                    name = str(s.get("name", "Anonymous")).strip()
                    tier = str(s.get("tier", "Supporter")).strip()
                    bg_c, fg_c, _bd = SUPPORTER_TIER_STYLES.get(tier.lower(), SUPPORTER_TIER_STYLES["supporter"])
                    tk.Label(r, text=name, bg=BG_CARD_ALT, fg=TEXT_MAIN, font=FONT_BODY).pack(side="left")
                    tk.Label(r, text=tier, bg=bg_c, fg=fg_c, font=FONT_SUB, padx=7, pady=1).pack(side="right")
                btn_row = tk.Frame(content, bg=BG_CARD)
                btn_row.pack()
                _BoxButton(btn_row, self._btns["support_wall_btn"], self._open_support_link, bg=BG_CARD).pack()
                tk.Label(
                    content,
                    text="Credit is 100% opt-in at checkout — use a handle or stay Anonymous.",
                    bg=BG_CARD,
                    fg=TEXT_DIM,
                    font=FONT_SUB,
                ).pack(pady=(8, 0))

        _render_supporters(list(LOCAL_SUPPORTERS))

        live_url = (SUPPORTERS_URL or "").strip()
        if live_url.startswith("https://"):
            def _fetch() -> None:
                try:
                    sep = "&" if "?" in live_url else "?"
                    fetch_url = f"{live_url}{sep}t={int(time.time())}"
                    req = urllib.request.Request(
                        fetch_url,
                        headers={
                            "Accept": "application/json",
                            "Cache-Control": "no-cache",
                            "User-Agent": "VidaPilot-Desktop/1.4",
                        },
                    )
                    with urllib.request.urlopen(req, timeout=5) as resp:
                        data = json.loads(resp.read().decode("utf-8"))
                    if isinstance(data, list):
                        def _apply_live() -> None:
                            if not win.winfo_exists():
                                return
                            sync_lbl.config(text="● Live synced with website", fg="#4ade80")
                            _render_supporters(data)
                        win.after(0, _apply_live)
                        return
                except Exception:
                    pass
                def _apply_offline() -> None:
                    if win.winfo_exists():
                        sync_lbl.config(text="Offline — showing cached list", fg=TEXT_DIM)
                win.after(0, _apply_offline)
            threading.Thread(target=_fetch, name="FetchSupporters", daemon=True).start()
        else:
            sync_lbl.config(text="Showing local supporters list", fg=TEXT_DIM)

    def _open_custom_tool_dialog(self) -> None:
        _, work_email = load_creator_links(self.safety.config)
        win = tk.Toplevel(self.root)
        win.title("Request Custom Tool — VidaPilot")
        self._set_locked_size(win, 432, 330)
        win.configure(bg=BG_OBSIDIAN)
        win.attributes("-topmost", True)
        _, ico_path = self._icon_paths_for_theme(self._active_theme_key)
        if ico_path.exists():
            try:
                win.iconbitmap(str(ico_path))
            except Exception:
                pass
        self._apply_dwm_seamless(win)

        card = _RoundedCard(win, fill_hex=BG_CARD, border_hex=BORDER, outer_bg=BG_OBSIDIAN, radius=12, pad_x=18, pad_y=16)
        card.pack(fill="both", expand=True, padx=16, pady=16)
        tk.Label(card.body, text="Request a Custom Tool", bg=BG_CARD, fg=TEXT_MAIN, font=FONT_TITLE).pack(anchor="w", pady=(0, 4))
        tk.Label(card.body, text="Tailored browser extensions, scrapers, or Windows workflows.", bg=BG_CARD, fg=TEXT_MUTED, font=FONT_SUB).pack(anchor="w", pady=(0, 10))
        tk.Label(card.body, text=work_email, bg=BG_CARD_ALT, fg=TEXT_MAIN, font=FONT_MONO, pady=7).pack(fill="x", pady=(0, 10))
        tk.Label(card.body, text=CUSTOM_TOOL_BRIEF_TEMPLATE.strip(), bg=BG_CARD_ALT, fg=TEXT_MUTED, font=FONT_MONO_SM, justify="left", padx=12, pady=9).pack(fill="x", pady=(0, 12))

        def _copy_brief() -> None:
            payload = f"To: {work_email}\nSubject: {CUSTOM_TOOL_SUBJECT}\n\n{CUSTOM_TOOL_BRIEF_TEMPLATE}"
            self.root.clipboard_clear()
            self.root.clipboard_append(payload)
            messagebox.showinfo("Copied", "Email address and project brief copied to clipboard.")

        def _open_mail() -> None:
            if is_placeholder_email(work_email):
                messagebox.showinfo("Set Work Email", "Set CREATOR_WORK_EMAIL in desktop_app/creator_config.py")
                return
            webbrowser.open(build_mailto_url(work_email))

        copy_pair = _make_box_pair("Copy Email & Brief", 176, 36, (250, 204, 21), (253, 224, 71), BG_CARD, (9, 9, 11, 255), None, None, font_size=11, radius=8, bold=True)
        mail_pair = _make_box_pair("Open Email App", 156, 36, MATTE_BTN, MATTE_BTN_HOVER, BG_CARD, (240, 240, 244, 255), MATTE_BORDER, MATTE_BORDER_HOVER, font_size=11, radius=8, bold=False)
        win._photos = (copy_pair, mail_pair)

        brow = tk.Frame(card.body, bg=BG_CARD)
        brow.pack(fill="x")
        _BoxButton(brow, copy_pair, _copy_brief, bg=BG_CARD).pack(side="left")
        _BoxButton(brow, mail_pair, _open_mail, bg=BG_CARD).pack(side="right")

    def _toggle_auto_start(self) -> None:
        self.safety.set_auto_start_on_prompt(not self.safety.auto_start_on_prompt, source="gui")

    def notify_arm_requested(self, client_name: str, action_name: str) -> None:
        def _show() -> None:
            if self.safety.armed:
                return
            self.arm_prompt_lbl.config(text=f"{client_name} requested {action_name}")
            if self._view_mode == "mini":
                self._set_view_mode("full")
            if self._active_tab != "control":
                self._set_active_tab("control")
            if not self.arm_prompt_card.winfo_ismapped():
                self.arm_prompt_card.pack(fill="x", padx=16, pady=(0, 12), before=self.clients_card)
                self._sync_control_window_height()
        self.root.after(0, _show)

    def _accept_arm_prompt(self) -> None:
        self._dismiss_arm_prompt()
        self.safety.set_armed(True, source="gui")

    def _dismiss_arm_prompt(self) -> None:
        if self.arm_prompt_card.winfo_ismapped():
            self.arm_prompt_card.pack_forget()
            self._sync_control_window_height()

    def _save_ai_rules(self) -> None:
        txt = self.guidelines_text.get("1.0", "end").strip()
        self.safety.set_ai_guidelines(txt, source="gui")
        self.rules_saved_lbl.config(text="Saved", fg=EMERALD)
        self.root.after(1600, lambda: self.rules_saved_lbl.config(text=""))

    def _reset_ai_rules(self) -> None:
        self.guidelines_text.delete("1.0", "end")
        self.guidelines_text.insert("1.0", DEFAULT_AI_GUIDELINES)
        self.safety.set_ai_guidelines(DEFAULT_AI_GUIDELINES, source="gui")
        self.rules_saved_lbl.config(text="Reset", fg=TEXT_MUTED)
        self.root.after(1400, lambda: self.rules_saved_lbl.config(text=""))

    def _save_blocked_apps(self) -> None:
        items = [s.strip() for s in self.blocked_apps_var.get().split(",") if s.strip()]
        self.safety.set_blocked_windows(items, source="gui")
        self.rules_saved_lbl.config(text="Apps saved", fg=EMERALD)
        self.root.after(1600, lambda: self.rules_saved_lbl.config(text=""))

    def _toggle_arm(self) -> None:
        self.safety.set_armed(not self.safety.armed, source="gui")

    def _trigger_estop(self) -> None:
        self.safety.emergency_stop("Stop Button", reset_auto_start=False)

    def _install_protocol(self) -> None:
        ok, msg = register_uri_scheme()
        sc_ok, sc_msg = ensure_windows_shortcuts(create_desktop=True)
        self._refresh_protocol_status()
        if ok:
            detail = f"Browser launch ready for vidapilot://\n\n{msg}"
            if sc_ok:
                detail += f"\n\n{sc_msg}"
            messagebox.showinfo("Auto-Launch Enabled", detail)
        else:
            messagebox.showerror("Protocol Error", msg)

    def _refresh_protocol_status(self) -> None:
        ok, _ = check_uri_scheme()
        self.proto_lbl.config(text="Auto-launch ready" if ok else "Auto-launch off", fg=EMERALD if ok else TEXT_DIM)

    def _decide_approval(self, approve: bool, disarm: bool) -> None:
        if not self._active_approval_id:
            return
        aid = self._active_approval_id
        self.server.resolve_approval(aid, approve, source="gui")
        if not approve and disarm:
            self.safety.emergency_stop("User denied action")

    def _test_capture_preview(self) -> None:
        verdict = self.safety.evaluate_action({"action": "capture_screen", "preview": True}, source="gui")
        if verdict["decision"] == "block":
            messagebox.showwarning("Capture Blocked", verdict["reason"])
            return
        res = self.controller.capture_screen(draw_grid=True, max_width=1280)
        if res.get("ok"):
            self.update_preview_from_controller()
            self.safety.log_event("gui", "capture", f"{res['screen_size'][0]}x{res['screen_size'][1]}", "ok", "")

    def update_preview_from_controller(self) -> None:
        img = self.controller.last_preview_image
        if img is None:
            return
        rounded = _round_image(img, 404, 227, radius=8, bg_hex=BG_CARD_ALT)
        self._preview_photo = ImageTk.PhotoImage(rounded)
        self.preview_canvas.delete("all")
        self.preview_canvas.create_image(202, 113, image=self._preview_photo, anchor="center")
        lp = self.controller.last_action_point
        sw, sh = self.controller.get_screen_size()
        self.telemetry_lbl.config(
            text=f"{sw}×{sh}  •  Last click: ({lp['norm_x']}, {lp['norm_y']})" if lp else f"{sw}×{sh}  •  Last click: —"
        )

    def _on_estop_ui(self, _reason: str) -> None:
        self.state_title_lbl.config(text="Stopped • Safe")
        self.m_state_lbl.config(text="Stopped • Safe")
        self.dot_canvas.itemconfig(self._state_dot, fill=CRIMSON)
        self.m_dot_canvas.itemconfig(self._m_state_dot, fill=CRIMSON)

    def _render_state(self, state: dict) -> None:
        armed = bool(state.get("armed", False))
        self._is_armed = armed
        theme = TIER_THEMES.get(self._active_theme_key, TIER_THEMES["free"])
        if armed:
            self.hero_card.set_border_color(theme["hero_armed"])
            self.mini_card.set_border_color(theme["hero_armed"])
            self.dot_canvas.itemconfig(self._state_dot, fill=ACCENT_YELLOW)
            self.m_dot_canvas.itemconfig(self._m_state_dot, fill=ACCENT_YELLOW)
            self.state_title_lbl.config(text="Control Active")
            self.m_state_lbl.config(text="Control Active")
            self.arm_btn.set_photos(self._btns["pause"])
            self.stop_btn.set_photos(self._btns["stop_live"])
            self.m_arm_btn.set_photos(self._btns["m_pause"])
            self.m_stop_btn.set_photos(self._btns["m_stop_live"])
        else:
            self.hero_card.set_border_color(theme["hero_idle"])
            self.mini_card.set_border_color(theme["hero_idle"])
            self.dot_canvas.itemconfig(self._state_dot, fill=EMERALD)
            self.m_dot_canvas.itemconfig(self._m_state_dot, fill=EMERALD)
            self.state_title_lbl.config(text="Protected • Standby")
            self.m_state_lbl.config(text="Protected • Standby")
            self.arm_btn.set_photos(self._btns[theme["start_key"]])
            self.stop_btn.set_photos(self._btns["stop_soft"])
            self.m_arm_btn.set_photos(self._btns[theme["m_start_key"]])
            self.m_stop_btn.set_photos(self._btns["m_stop_soft"])

        mode = state.get("safety_mode", "confirm_risky")
        for key, _lbl, _desc in MODE_SEGMENTS:
            self._seg_btns[key].set_photos(self._btns[f"seg_{key}_{'on' if key == mode else 'off'}"])
        self.mode_desc_lbl.config(text=MODE_DESC.get(mode, MODE_DESC["confirm_risky"]))

        auto_on = bool(state.get("auto_start_on_prompt", False))
        self.autostart_btn.set_photos(self._btns["autostart_on" if auto_on else "autostart_off"])
        if armed and self.arm_prompt_card.winfo_ismapped():
            self.arm_prompt_card.pack_forget()
            self._sync_control_window_height()

        vpreset = str(state.get("vision_preset", "eco"))
        for vkey in ("eco", "balanced", "crisp"):
            self._vis_btns[vkey].set_photos(self._btns[f"vis_{vkey}_{'on' if vkey == vpreset else 'off'}"])
        self.vis_desc_lbl.config(text=VISION_PRESETS.get(vpreset, VISION_PRESETS["eco"])["desc"])
        self._refresh_turbo_button()

        self._update_conn_badges()

        pending = state.get("pending_approvals") or []
        if pending:
            if self._view_mode == "mini":
                self._set_view_mode("full")
            if self._active_tab != "control":
                self._set_active_tab("control")
            top = pending[0]
            self._active_approval_id = top.get("approval_id")
            summary = json.dumps(top.get("details", {}), ensure_ascii=False)
            self.approval_detail.config(
                text=f"Reason: {top.get('reason')}\nWindow: {top.get('window_title') or '(unknown)'}\n{summary[:140]}"
            )
            if not self.approval_card.winfo_ismapped():
                self.approval_card.pack(fill="x", padx=16, pady=(0, 12), before=self.clients_card)
                self._sync_control_window_height()
        else:
            self._active_approval_id = None
            if self.approval_card.winfo_ismapped():
                self.approval_card.pack_forget()
                self._sync_control_window_height()

    def _append_log(self, entry: dict) -> None:
        ts = str(entry.get("timestamp", ""))[-8:]
        dec = str(entry.get("decision", "")).upper()
        act = str(entry.get("action", ""))
        tgt = str(entry.get("target", ""))
        self._log_entries.append(f"{ts}  {dec:8s}  {act} {tgt}")
        self._log_entries = self._log_entries[-7:]
        self.log_label.config(text="\n".join(self._log_entries))

    def set_extension_status(self, connected: bool) -> None:
        self.root.after(0, lambda: self._render_clients(self.server.get_connected_clients()))

    def schedule_preview_update(self) -> None:
        self.root.after(0, self.update_preview_from_controller)

    def flash_click_ring(self, px: int, py: int) -> None:
        def _spawn():
            try:
                size = 64
                win = tk.Toplevel(self.root)
                win.overrideredirect(True)
                win.attributes("-topmost", True)
                win.configure(bg="black")
                win.attributes("-transparentcolor", "black")
                win.geometry(f"{size}x{size}+{int(px - size // 2)}+{int(py - size // 2)}")
                c = tk.Canvas(win, width=size, height=size, bg="black", highlightthickness=0)
                c.pack()
                c.create_oval(6, 6, size - 6, size - 6, outline="#ff2d55", width=4)
                c.create_oval(20, 20, size - 20, size - 20, outline=ACCENT_YELLOW, width=2)
                win.after(400, win.destroy)
            except Exception:
                pass
        self.root.after(0, _spawn)

    def _periodic_refresh(self) -> None:
        self.safety.prune_expired_approvals()
        self._render_clients(self.server.get_connected_clients())
        self.root.after(1000, self._periodic_refresh)

    def _handle_close(self) -> None:
        if self._on_close:
            self._on_close()
        self.root.destroy()

    def run(self) -> None:
        self.root.mainloop()
