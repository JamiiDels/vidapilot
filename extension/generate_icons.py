"""Generate bold, premium Neon-Yellow 'Shooting-Star PC' squircle icons.

Rendered on a 2048x2048 master canvas with feathered squircle alpha masking,
top glass sheen, crisp gold rim, and enlarged Shooting-Star PC mark so the logo
pops cleanly even at 16x16 Windows title-bar sizes and 256x256 app icons.

Outputs:
- extension/icons/icon16.png, icon32.png, icon48.png, icon128.png
- desktop_app/app_icon.png (256x256)
- desktop_app/app_icon.ico (multi-size Windows icon)
- docs/logo.png (256x256, if docs/ exists or created)
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import List, Tuple

from PIL import Image, ImageDraw, ImageFilter


Point = Tuple[float, float]


def _cubic_bezier(p0: Point, p1: Point, p2: Point, p3: Point, steps: int = 120) -> List[Point]:
    pts: List[Point] = []
    for i in range(steps + 1):
        t = i / float(steps)
        mt = 1.0 - t
        x = (mt**3) * p0[0] + 3 * (mt**2) * t * p1[0] + 3 * mt * (t**2) * p2[0] + (t**3) * p3[0]
        y = (mt**3) * p0[1] + 3 * (mt**2) * t * p1[1] + 3 * mt * (t**2) * p2[1] + (t**3) * p3[1]
        pts.append((x, y))
    return pts


def _four_point_star(cx: float, cy: float, r_out: float, r_in: float) -> List[Point]:
    pts: List[Point] = []
    for i in range(8):
        angle = (math.pi / 4.0) * i - (math.pi / 2.0)
        r = r_out if i % 2 == 0 else r_in
        pts.append((cx + math.cos(angle) * r, cy + math.sin(angle) * r))
    return pts


def _ribbon(top_curve: List[Point], bot_curve: List[Point]) -> List[Point]:
    return list(top_curve) + list(reversed(bot_curve))


PALETTES = {
    "free": {
        "glow": (82, 64, 8),
        "base_b_add": 5,
        "rim_halo": (250, 204, 21, 140),
        "rim_crisp": (250, 204, 21, 195),
        "tail_u": (255, 218, 0, 235),
        "tail_m": (255, 236, 0, 255),
        "tail_l": (255, 204, 0, 225),
        "tail_r": (255, 255),
        "tail_g": (176, 242),
        "tail_b": (0, 52),
        "sp_b1": (255, 228, 0, 245),
        "sp_b2": (255, 215, 0, 230),
        "sp_c1": (255, 252, 205, 255),
        "sp_c2": (255, 248, 185, 245),
        "bloom_w": (255, 190, 0),
        "bloom_w_star": (255, 238, 95, 255),
        "bloom_m": (255, 236, 0),
        "bloom_m_star": (255, 250, 180, 255),
        "mon_fill": (14, 14, 20, 255),
        "mon_outline": (250, 224, 21, 255),
        "mon_bevel": (255, 253, 212, 210),
        "neck": (250, 212, 16, 255),
        "base": (250, 224, 21, 255),
        "star_outer": (250, 230, 50, 255),
        "star_inner": (255, 255, 240, 255),
    },
    "pro": {
        "glow": (105, 76, 18),
        "base_b_add": 2,
        "rim_halo": (217, 152, 16, 150),
        "rim_crisp": (234, 179, 8, 210),
        "tail_u": (252, 200, 62, 235),
        "tail_m": (252, 220, 96, 255),
        "tail_l": (224, 168, 28, 225),
        "tail_r": (244, 254),
        "tail_g": (155, 228),
        "tail_b": (16, 115),
        "sp_b1": (245, 202, 72, 245),
        "sp_b2": (224, 174, 34, 230),
        "sp_c1": (255, 246, 202, 255),
        "sp_c2": (255, 238, 176, 245),
        "bloom_w": (217, 152, 16),
        "bloom_w_star": (254, 232, 140, 255),
        "bloom_m": (242, 194, 48),
        "bloom_m_star": (255, 248, 205, 255),
        "mon_fill": (18, 14, 8, 255),
        "mon_outline": (242, 194, 48, 255),
        "mon_bevel": (255, 248, 205, 220),
        "neck": (218, 165, 32, 255),
        "base": (242, 194, 48, 255),
        "star_outer": (250, 216, 98, 255),
        "star_inner": (255, 252, 232, 255),
    },
    "team": {
        "glow": (24, 78, 118),
        "base_b_add": 12,
        "rim_halo": (14, 165, 233, 155),
        "rim_crisp": (56, 189, 248, 215),
        "tail_u": (102, 208, 252, 235),
        "tail_m": (186, 230, 253, 255),
        "tail_l": (56, 189, 248, 225),
        "tail_r": (56, 224),
        "tail_g": (170, 242),
        "tail_b": (235, 255),
        "sp_b1": (125, 211, 252, 245),
        "sp_b2": (56, 189, 248, 230),
        "sp_c1": (240, 249, 255, 255),
        "sp_c2": (224, 242, 254, 245),
        "bloom_w": (14, 165, 233),
        "bloom_w_star": (186, 230, 253, 255),
        "bloom_m": (125, 211, 252),
        "bloom_m_star": (240, 249, 255, 255),
        "mon_fill": (10, 16, 24, 255),
        "mon_outline": (125, 211, 252, 255),
        "mon_bevel": (240, 249, 255, 225),
        "neck": (56, 189, 248, 255),
        "base": (148, 220, 254, 255),
        "star_outer": (186, 230, 253, 255),
        "star_inner": (248, 252, 255, 255),
    },
}


def _render_shooting_star_pc(size: int = 2048, variant: str = "free") -> Image.Image:
    pal = PALETTES.get(variant, PALETTES["free"])
    s = size
    cx, cy = s / 2.0, s / 2.0

    # 1. Rich obsidian squircle badge with subtle top sheen & tier glow behind monitor
    bg = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    px = bg.load()
    glow_cx, glow_cy = s * 0.62, s * 0.34
    gr, gg, gb = pal["glow"]
    b_add = pal["base_b_add"]
    for y in range(s):
        yn = y / float(s)
        dy_g = (y - glow_cy) / (s * 0.56)
        top_sheen = max(0.0, 1.0 - yn * 2.1) * 20.0
        for x in range(s):
            dx_c = (x - cx) / (s * 0.5)
            dy_c = (y - cy) / (s * 0.5)
            dist_c = min(1.0, math.sqrt(dx_c * dx_c + dy_c * dy_c))
            base = 26.0 * (1.0 - dist_c * 0.55) + top_sheen
            dx_g = (x - glow_cx) / (s * 0.56)
            dist_g = min(1.0, math.sqrt(dx_g * dx_g + dy_g * dy_g))
            warm = (1.0 - dist_g) ** 2.1
            r = min(255, int(round(base + warm * gr)))
            g = min(255, int(round(base + warm * gg)))
            b = min(255, int(round(base + b_add + warm * gb)))
            px[x, y] = (r, g, b, 255)

    # Butter-smooth squircle mask (fills frame ~35% bolder than a small circle!)
    pad = 24
    rad = 460
    mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(mask).rounded_rectangle([pad, pad, s - pad, s - pad], radius=rad, fill=255)
    squircle_mask = mask.filter(ImageFilter.GaussianBlur(1.5))

    canvas = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    canvas.paste(bg, (0, 0), mask=squircle_mask)

    # Subtle luminous outer rim + soft inner halo
    rim_halo = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    ImageDraw.Draw(rim_halo, "RGBA").rounded_rectangle(
        [pad + 20, pad + 20, s - pad - 20, s - pad - 20],
        radius=rad - 18,
        outline=pal["rim_halo"],
        width=60,
    )
    rim_halo = rim_halo.filter(ImageFilter.GaussianBlur(28))
    canvas = Image.alpha_composite(canvas, rim_halo)

    rim_crisp = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    ImageDraw.Draw(rim_crisp, "RGBA").rounded_rectangle(
        [pad + 18, pad + 18, s - pad - 18, s - pad - 18],
        radius=rad - 16,
        outline=pal["rim_crisp"],
        width=44,
    )
    canvas = Image.alpha_composite(canvas, rim_crisp)

    # 2. Bold aerodynamic comet tails sweeping from bottom-left into the PC
    tail_upper = _ribbon(
        _cubic_bezier((190, 1405), (410, 1085), (565, 800), (805, 575)),
        _cubic_bezier((190, 1405), (465, 1140), (620, 875), (820, 725)),
    )
    tail_main = _ribbon(
        _cubic_bezier((135, 1820), (420, 1455), (600, 1125), (890, 800)),
        _cubic_bezier((135, 1820), (540, 1545), (760, 1300), (1075, 1055)),
    )
    tail_lower = _ribbon(
        _cubic_bezier((455, 1885), (685, 1590), (855, 1320), (1080, 1065)),
        _cubic_bezier((455, 1885), (775, 1630), (990, 1410), (1240, 1125)),
    )

    tails_raw = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    td = ImageDraw.Draw(tails_raw, "RGBA")
    td.polygon(tail_upper, fill=pal["tail_u"])
    td.polygon(tail_main, fill=pal["tail_m"])
    td.polygon(tail_lower, fill=pal["tail_l"])

    tr0, tr1 = pal["tail_r"]
    tg0, tg1 = pal["tail_g"]
    tb0, tb1 = pal["tail_b"]
    tail_grad = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    tgp = tail_grad.load()
    trp = tails_raw.load()
    for y in range(s):
        for x in range(s):
            sr, sg, sb, sa = trp[x, y]
            if sa == 0:
                continue
            prog = ((x - 150) * 0.72 + (1860 - y) * 0.69) / 1180.0
            prog = max(0.0, min(1.0, prog))
            alpha = int(round(sa * (prog ** 0.62)))
            r = int(round(tr0 + (tr1 - tr0) * prog))
            g = int(round(tg0 + (tg1 - tg0) * prog))
            b = int(round(tb0 + (tb1 - tb0) * (prog ** 1.4)))
            tgp[x, y] = (r, g, b, alpha)

    tail_bloom = tail_grad.filter(ImageFilter.GaussianBlur(44))
    canvas = Image.alpha_composite(canvas, tail_bloom)
    canvas = Image.alpha_composite(canvas, tail_grad)

    # Crisp companion sparkles
    sp1 = _four_point_star(350, 1085, 86, 25)
    sp2 = _four_point_star(755, 1605, 72, 21)
    sp_bloom = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    spd_b = ImageDraw.Draw(sp_bloom, "RGBA")
    spd_b.polygon(sp1, fill=pal["sp_b1"])
    spd_b.polygon(sp2, fill=pal["sp_b2"])
    canvas = Image.alpha_composite(canvas, sp_bloom.filter(ImageFilter.GaussianBlur(24)))

    sp_core = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    spd = ImageDraw.Draw(sp_core, "RGBA")
    spd.polygon(sp1, fill=pal["sp_c1"])
    spd.polygon(sp2, fill=pal["sp_c2"])
    canvas = Image.alpha_composite(canvas, sp_core)

    # 3. Enlarged Hero "Star" Head = Glowing Rounded PC Monitor
    m_left, m_top, m_right, m_bottom = 620, 265, 1805, 1115
    m_rad = 165
    m_stroke = 138
    m_cx = (m_left + m_right) / 2.0
    m_cy = (m_top + m_bottom) / 2.0
    neck_box = [int(m_cx - 80), m_bottom - 24, int(m_cx + 80), m_bottom + 170]
    base_box = [int(m_cx - 270), m_bottom + 135, int(m_cx + 270), m_bottom + 245]
    star_outer = _four_point_star(m_cx, m_cy, 255, 76)
    star_inner = _four_point_star(m_cx, m_cy, 155, 46)

    bw = pal["bloom_w"]
    bm = pal["bloom_m"]
    pc_bloom_w = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    pbw = ImageDraw.Draw(pc_bloom_w, "RGBA")
    pbw.rounded_rectangle([m_left, m_top, m_right, m_bottom], radius=m_rad, outline=(*bw, 245), width=m_stroke + 36)
    pbw.rectangle(neck_box, fill=(*bw, 235))
    pbw.rounded_rectangle(base_box, radius=55, fill=(*bw, 235))
    pbw.polygon(star_outer, fill=pal["bloom_w_star"])
    canvas = Image.alpha_composite(canvas, pc_bloom_w.filter(ImageFilter.GaussianBlur(60)))

    pc_bloom_m = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    pbm = ImageDraw.Draw(pc_bloom_m, "RGBA")
    pbm.rounded_rectangle([m_left, m_top, m_right, m_bottom], radius=m_rad, outline=(*bm, 255), width=m_stroke + 10)
    pbm.rectangle(neck_box, fill=(*bm, 255))
    pbm.rounded_rectangle(base_box, radius=55, fill=(*bm, 255))
    pbm.polygon(star_outer, fill=pal["bloom_m_star"])
    canvas = Image.alpha_composite(canvas, pc_bloom_m.filter(ImageFilter.GaussianBlur(20)))

    pc_core = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    pcd = ImageDraw.Draw(pc_core, "RGBA")
    pcd.rounded_rectangle(
        [m_left, m_top, m_right, m_bottom],
        radius=m_rad,
        fill=pal["mon_fill"],
        outline=pal["mon_outline"],
        width=m_stroke,
    )
    pcd.rounded_rectangle(
        [m_left + 18, m_top + 18, m_right - 18, m_bottom - 18],
        radius=m_rad - 14,
        fill=None,
        outline=pal["mon_bevel"],
        width=26,
    )
    pcd.rectangle(neck_box, fill=pal["neck"])
    pcd.rounded_rectangle(base_box, radius=55, fill=pal["base"])
    pcd.polygon(star_outer, fill=pal["star_outer"])
    pcd.polygon(star_inner, fill=pal["star_inner"])
    canvas = Image.alpha_composite(canvas, pc_core)

    final = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    final.paste(canvas, (0, 0), mask=squircle_mask)
    return final


def main() -> None:
    ext_dir = Path(__file__).resolve().parent
    root_dir = ext_dir.parent
    icons_dir = ext_dir / "icons"
    desktop_dir = root_dir / "desktop_app"
    docs_dir = root_dir / "docs"
    icons_dir.mkdir(parents=True, exist_ok=True)
    desktop_dir.mkdir(parents=True, exist_ok=True)
    docs_dir.mkdir(parents=True, exist_ok=True)

    ico_sizes = [(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]

    # 1. Free (Neon-Yellow signature)
    master = _render_shooting_star_pc(2048, variant="free")
    for sz in (16, 32, 48, 128):
        master.resize((sz, sz), Image.Resampling.LANCZOS).save(icons_dir / f"icon{sz}.png", format="PNG")
    app_256 = master.resize((256, 256), Image.Resampling.LANCZOS)
    app_256.save(desktop_dir / "app_icon.png", format="PNG")
    app_256.save(docs_dir / "logo.png", format="PNG")
    master.save(desktop_dir / "app_icon.ico", format="ICO", sizes=ico_sizes)

    # 2. Pro (Brushed Champagne Gold)
    pro_master = _render_shooting_star_pc(2048, variant="pro")
    pro_master.resize((48, 48), Image.Resampling.LANCZOS).save(icons_dir / "icon48_pro.png", format="PNG")
    pro_master.resize((256, 256), Image.Resampling.LANCZOS).save(desktop_dir / "app_icon_pro.png", format="PNG")
    pro_master.save(desktop_dir / "app_icon_pro.ico", format="ICO", sizes=ico_sizes)

    # 3. Studio (Brushed Titanium-Cyan)
    studio_master = _render_shooting_star_pc(2048, variant="team")
    studio_master.resize((48, 48), Image.Resampling.LANCZOS).save(icons_dir / "icon48_studio.png", format="PNG")
    studio_master.resize((256, 256), Image.Resampling.LANCZOS).save(desktop_dir / "app_icon_studio.png", format="PNG")
    studio_master.save(desktop_dir / "app_icon_studio.ico", format="ICO", sizes=ico_sizes)

    print(f"Generated Free (Neon Yellow), Pro (Gold), and Studio (Titanium) icons in {icons_dir}, {desktop_dir}, and {docs_dir}")


if __name__ == "__main__":
    main()
