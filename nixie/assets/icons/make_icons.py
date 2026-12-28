#!/usr/bin/env python3
"""Generate the Nixie icon set locally (Pillow) — no binaries in the repo.

The repo intentionally ships without icon binaries; `nixie app` and the
installers fall back gracefully when they're absent. Run this script if you
want the branded window/menu icon:

    python nixie/assets/icons/make_icons.py

Only missing files are created — a hand-drawn icon you placed yourself is
never overwritten. Produces:
    nixie-icon-512.png  (512px master)
    nixie-icon.png      (256px, Linux window/menu icon)
    nixie-icon.ico      (Windows, 16-256px)
(.icns for macOS is skipped — e.g. `png2icns nixie-icon.icns nixie-icon-512.png`)
"""
from __future__ import annotations

from pathlib import Path

HERE = Path(__file__).resolve().parent
BG = (7, 11, 18, 255)        # #070b12 — dashboard background
CYAN = (34, 211, 238)        # #22d3ee
PINK = (244, 114, 182)       # #f472b6


def _rounded_bg(size: int, radius_ratio: float = 0.185):
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    r = int(size * radius_ratio)
    d.rounded_rectangle([0, 0, size - 1, size - 1], radius=r, fill=BG)
    # faint neon rim
    for i in range(3):
        d.rounded_rectangle(
            [i, i, size - 1 - i, size - 1 - i], radius=r - i,
            outline=(CYAN[0], CYAN[1], CYAN[2], 26 - i * 7), width=2,
        )
    return img


def _draw_n(size: int):
    """The neon N: two vertical bars + a diagonal, drawn as polygons (no
    fonts needed) with a soft glow underneath."""
    from PIL import Image, ImageDraw, ImageFilter

    bar_w = size * 0.115
    top, bottom = size * 0.24, size * 0.76
    left = size * 0.295
    right = size * 0.585
    shapes = [
        # left bar (cyan)
        ([(left, top), (left + bar_w, top), (left + bar_w, bottom), (left, bottom)], CYAN),
        # right bar (pink)
        ([(right, top), (right + bar_w, top), (right + bar_w, bottom), (right, bottom)], PINK),
        # diagonal (blend cyan -> pink via a middle tone)
        (
            [
                (left, top + bar_w * 1.2),
                (left + bar_w, top + bar_w * 0.45),
                (right + bar_w, bottom - bar_w * 1.2),
                (right, bottom - bar_w * 0.45),
            ],
            tuple((c + p) // 2 for c, p in zip(CYAN, PINK)),
        ),
    ]
    glow = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    for pts, color in shapes:
        gd.polygon(pts, fill=color + (150,))
    glow = glow.filter(ImageFilter.GaussianBlur(size * 0.035))

    art = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    ad = ImageDraw.Draw(art)
    for pts, color in shapes:
        ad.polygon(pts, fill=color + (255,))
    out = _rounded_bg(size)
    out.alpha_composite(glow)
    out.alpha_composite(art)
    return out


def main() -> int:
    try:
        from PIL import Image
    except ImportError:
        print("Pillow nahi mila — pip install Pillow, phir dobara chalao.")
        return 1

    master = _draw_n(512)
    made = []

    p512 = HERE / "nixie-icon-512.png"
    if not p512.is_file():
        master.save(p512)
        made.append(p512.name)

    p256 = HERE / "nixie-icon.png"
    if not p256.is_file():
        master.resize((256, 256), Image.LANCZOS).save(p256)
        made.append(p256.name)

    pico = HERE / "nixie-icon.ico"
    if not pico.is_file():
        master.resize((256, 256), Image.LANCZOS).save(
            pico, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
        )
        made.append(pico.name)

    if made:
        print("✓ icons generated: " + ", ".join(made))
    else:
        print("✓ icons already upar se hain — kuch nahi badla")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
