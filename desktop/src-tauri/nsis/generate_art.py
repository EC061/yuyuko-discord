# /// script
# requires-python = ">=3.11"
# dependencies = ["pillow>=11"]
# ///
"""Generates the bitmaps used by the custom NSIS installer (see installer.nsi / modern-ui.nsh).

    uv run desktop/src-tauri/nsis/generate_art.py

Outputs (next to this script):
  * art-<height>.bmp  side-panel artwork, several heights so the installer can pick the one closest to the
                      panel's on-screen size at the current DPI (GDI only does nearest-neighbour scaling).
  * logo.ico          multi-size app logo (16-96 px) so small sizes are not downscaled by Windows.
"""

from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

HERE = Path(__file__).resolve().parent
ICON_PNG = HERE.parent / "icons" / "icon.png"

# Panel aspect (width / height). modern-ui.nsh sizes the panel control with the same ratio.
ASPECT = 0.48
HEIGHTS = (360, 480, 640, 860, 1150)
SUPERSAMPLE = 2

# Porcelain Police · Dark tokens (desktop/src/lib/themes.ts)
BG_TOP = (22, 41, 90)
BG_MID = (14, 26, 54)
BG_BOTTOM = (10, 16, 29)
CONTENT_BG = (15, 23, 39)  # window background next to the panel (bgCard)
ACCENT = (59, 130, 246)
ACCENT_LIGHT = (124, 176, 255)
CYAN = (14, 165, 233)
FRIENDLY = (45, 212, 191)
ENEMY = (248, 113, 113)
STRIPE = ((30, 64, 175), (59, 130, 246), (14, 165, 233), (239, 68, 68))


def lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def lerp_rgb(c1, c2, t):
    return tuple(round(lerp(x, y, t)) for x, y in zip(c1, c2))


def vertical_gradient(w: int, h: int) -> Image.Image:
    col = Image.new("RGB", (1, h))
    px = col.load()
    for y in range(h):
        v = y / (h - 1)
        px[0, y] = lerp_rgb(BG_TOP, BG_MID, v / 0.5) if v < 0.5 else lerp_rgb(BG_MID, BG_BOTTOM, (v - 0.5) / 0.5)
    return col.resize((w, h))


def radial_alpha(w: int, h: int, cx: float, cy: float, radius: float, peak: float) -> Image.Image:
    """Gaussian-ish glow mask, computed small then upscaled (it is perfectly smooth)."""
    sw, sh = max(8, w // 8), max(8, h // 8)
    mask = Image.new("L", (sw, sh))
    px = mask.load()
    for y in range(sh):
        for x in range(sw):
            d = math.hypot(x / sw * w - cx, y / sh * h - cy) / radius
            px[x, y] = round(255 * peak * math.exp(-2.6 * d * d))
    return mask.resize((w, h), Image.BICUBIC)


def glow(base: Image.Image, color, cx, cy, radius, peak):
    layer = Image.new("RGB", base.size, color)
    return Image.composite(layer, base, radial_alpha(base.width, base.height, cx, cy, radius, peak))


def overlay(base: Image.Image, draw_fn, blur: float = 0) -> Image.Image:
    """Draws RGBA shapes on a transparent layer and alpha-composites them onto `base`."""
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw_fn(ImageDraw.Draw(layer))
    if blur:
        layer = layer.filter(ImageFilter.GaussianBlur(blur))
    out = base.convert("RGBA")
    out.alpha_composite(layer)
    return out.convert("RGB")


def render_master(h: int) -> Image.Image:
    w = round(h * ASPECT)
    img = vertical_gradient(w, h)
    cx, cy = w * 0.5, h * 0.36
    img = glow(img, ACCENT, cx, cy, w * 0.95, 0.55)
    img = glow(img, CYAN, w * 0.12, h * 0.86, w * 0.75, 0.20)
    img = glow(img, ENEMY, w * 0.98, h * 0.70, w * 0.45, 0.07)

    unit = h / 314  # 1 "design pixel" at the 100% panel height
    rings = [w * f for f in (0.15, 0.28, 0.41, 0.54)]

    # Dotted grid fading in towards the bottom.
    def grid(d: ImageDraw.ImageDraw):
        step = w / 11
        r = 0.9 * unit
        y = h * 0.62
        while y < h:
            a = round(28 * min(1, (y - h * 0.62) / (h * 0.25)))
            x = step / 2
            while x < w:
                d.ellipse((x - r, y - r, x + r, y + r), fill=(200, 220, 255, a))
                x += step
            y += step

    img = overlay(img, grid)

    # Radar sweep wedge (trailing fade) clipped to the outer ring.
    sweep_lead = -28.0
    sweep_span = 85.0

    def sweep(d: ImageDraw.ImageDraw):
        R = rings[-1]
        steps = 90
        for i in range(steps):
            t = i / steps
            a0 = sweep_lead - sweep_span + sweep_span * t
            a1 = a0 + sweep_span / steps + 0.4
            alpha = round(95 * t**2.2)
            d.pieslice((cx - R, cy - R, cx + R, cy + R), a0, a1, fill=(*ACCENT_LIGHT, alpha))

    img = overlay(img, sweep)

    def rings_and_axes(d: ImageDraw.ImageDraw):
        lw = max(1, round(1.1 * unit))
        for i, r in enumerate(rings):
            a = (46, 40, 32, 24)[i]
            d.ellipse((cx - r, cy - r, cx + r, cy + r), outline=(190, 215, 255, a), width=lw)
        R = rings[-1]
        d.line((cx - R, cy, cx + R, cy), fill=(190, 215, 255, 18), width=lw)
        d.line((cx, cy - R, cx, cy + R), fill=(190, 215, 255, 18), width=lw)
        # Leading edge of the sweep.
        ang = math.radians(sweep_lead)
        d.line((cx, cy, cx + R * math.cos(ang), cy + R * math.sin(ang)), fill=(*ACCENT_LIGHT, 150), width=lw + 1)

    img = overlay(img, rings_and_axes)

    blips = [
        (FRIENDLY, -150, 0.30),
        (FRIENDLY, 160, 0.46),
        (FRIENDLY, 110, 0.20),
        (ENEMY, -50, 0.36),
        (ENEMY, 25, 0.50),
        (ENEMY, -75, 0.48),
    ]

    def blip_points():
        for color, deg, frac in blips:
            a = math.radians(deg)
            yield color, cx + w * frac * math.cos(a), cy + w * frac * math.sin(a)

    def blip_glow(d: ImageDraw.ImageDraw):
        r = 7.5 * unit
        for color, x, y in blip_points():
            d.ellipse((x - r, y - r, x + r, y + r), fill=(*color, 120))
        r = 9 * unit
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(*ACCENT_LIGHT, 140))

    img = overlay(img, blip_glow, blur=5 * unit)

    def blip_core(d: ImageDraw.ImageDraw):
        r = 2.4 * unit
        for color, x, y in blip_points():
            d.ellipse((x - r, y - r, x + r, y + r), fill=(*color, 255))
        r = 3.2 * unit
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(235, 244, 255, 255))

    img = overlay(img, blip_core)

    # Soft blend into the window background along the right edge.
    fade = Image.new("L", (w, 1))
    fpx = fade.load()
    for x in range(w):
        t = max(0.0, (x / w - 0.80) / 0.20)
        fpx[x, 0] = round(255 * 0.55 * t * t)
    img = Image.composite(Image.new("RGB", (w, h), CONTENT_BG), img, fade.resize((w, h)))

    # Brand stripe along the bottom edge.
    stripe_h = max(2, round(3 * unit))
    stripe = Image.new("RGB", (w, 1))
    spx = stripe.load()
    for x in range(w):
        t = x / (w - 1) * (len(STRIPE) - 1)
        i = min(int(t), len(STRIPE) - 2)
        spx[x, 0] = lerp_rgb(STRIPE[i], STRIPE[i + 1], t - i)
    img.paste(stripe.resize((w, stripe_h)), (0, h - stripe_h))
    return img


def write_art() -> None:
    master = render_master(max(HEIGHTS) * SUPERSAMPLE)
    for h in HEIGHTS:
        w = round(h * ASPECT)
        out = master.resize((w, h), Image.LANCZOS)
        # Guard against any accidental alpha / palette conversion: NSIS wants a plain 24-bit BMP.
        out.convert("RGB").save(HERE / f"art-{h}.bmp", format="BMP")
        print(f"art-{h}.bmp {w}x{h}")


def write_logo() -> None:
    src = Image.open(ICON_PNG).convert("RGBA")
    sizes = [(s, s) for s in (16, 20, 24, 32, 40, 48, 64, 72, 80, 96) if s <= src.width]
    src.save(HERE / "logo.ico", format="ICO", sizes=sizes)
    print("logo.ico", sizes)


if __name__ == "__main__":
    write_art()
    write_logo()
