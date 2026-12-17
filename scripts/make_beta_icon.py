"""Draws Clipzzz BETA's icon: the crab logo with an orange BETA band, so the test
copy is easy to tell apart on the desktop and taskbar.

    .venv\\Scripts\\python.exe scripts\\make_beta_icon.py

Writes assets/branding/clipzzz-beta.ico. Run it again after changing the logo.
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

REPO = Path(__file__).resolve().parents[1]
LOGO = REPO / "assets" / "branding" / "stanley-clip-studio-crab.png"
OUT = REPO / "assets" / "branding" / "clipzzz-beta.ico"
ORANGE = (255, 138, 36, 255)
INK = (29, 21, 34, 255)


def _font(size: int) -> ImageFont.ImageFont:
    for name in ("arialbd.ttf", "segoeuib.ttf", "DejaVuSans-Bold.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def icon(size: int = 256) -> Image.Image:
    base = Image.open(LOGO).convert("RGBA").resize((size, size), Image.LANCZOS)
    draw = ImageDraw.Draw(base)
    band = round(size * 0.30)
    top = size - band
    draw.rounded_rectangle((0, top, size - 1, size - 1), radius=round(size * 0.12), fill=ORANGE, outline=INK, width=max(1, size // 64))
    font = _font(round(band * 0.72))
    box = draw.textbbox((0, 0), "BETA", font=font)
    x = (size - (box[2] - box[0])) / 2 - box[0]
    y = top + (band - (box[3] - box[1])) / 2 - box[1]
    draw.text((x, y), "BETA", font=font, fill=INK)
    return base


def main() -> None:
    big = icon(256)
    big.save(OUT, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print(f"{OUT.relative_to(REPO)} written")


if __name__ == "__main__":
    main()
