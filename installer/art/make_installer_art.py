"""Draws the installer's beach artwork from the crab logo (run once after changing the logo).

    .venv\\Scripts\\python.exe installer\\art\\make_installer_art.py

Writes into installer/art/:
  wizard-back-*.png    dusk beach behind every page (dark enough for light text)
  wizard-image-*.png   tall welcome/finish panel: the crab on yellow, sea and sand
  wizard-small-*.png   crab tile shown at the top of each step
  crab-strip.png       beach strip under the progress bar
  crab-walk-0..3.png   transparent crab frames that scuttle along the strip
"""
from __future__ import annotations

import math
import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

HERE = Path(__file__).resolve().parent
LOGO = HERE.parents[1] / "assets" / "branding" / "stanley-clip-studio-crab.png"
FONT = Path("C:/Windows/Fonts/ariblk.ttf")

YELLOW = (255, 199, 30)
ORANGE = (242, 108, 29)
INK = (43, 27, 16)
SEA = (20, 86, 94)
SEA_DEEP = (11, 46, 56)
FOAM = (196, 236, 222)
SAND = (233, 170, 74)
SAND_DARK = (178, 116, 44)


def lerp(a, b, t):
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))


def grain(img: Image.Image, amount: int, seed: int, colour=INK) -> Image.Image:
    """Woodcut-style specks, like the logo's print texture."""
    rnd = random.Random(seed)
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    w, h = img.size
    for _ in range(amount):
        x, y = rnd.randrange(w), rnd.randrange(h)
        length = rnd.randint(1, max(2, w // 160))
        draw.line((x, y, x + length, y + rnd.choice((0, 0, 1))), fill=(*colour, rnd.randint(25, 70)))
    return Image.alpha_composite(img.convert("RGBA"), layer)


def crab_cutout() -> Image.Image:
    """The crab from the logo with the yellow background removed (inner specks kept)."""
    logo = Image.open(LOGO).convert("RGB")
    w, h = logo.size
    px = logo.load()
    background = Image.new("L", (w, h), 0)
    bg = background.load()
    # Flood the yellow that touches the edges; yellow specks inside the crab stay.
    stack = [(0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)]
    def is_yellow(c):
        r, g, b = c
        return r > 200 and g > 150 and b < 120 and abs(r - g) < 90
    while stack:
        x, y = stack.pop()
        if x < 0 or y < 0 or x >= w or y >= h or bg[x, y] or not is_yellow(px[x, y]):
            continue
        bg[x, y] = 255
        stack.extend(((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)))
    alpha = Image.eval(background, lambda v: 255 - v).filter(ImageFilter.GaussianBlur(1.2))
    crab = logo.convert("RGBA")
    crab.putalpha(alpha)
    return crab.crop(crab.getbbox())


def waves(draw: ImageDraw.ImageDraw, w: int, top: int, bottom: int, seed: int, colour, step: int):
    rnd = random.Random(seed)
    y = top + step // 2
    while y < bottom:
        phase = rnd.random() * math.tau
        amp = max(2, step // 5)
        pts = [(x, y + amp * math.sin(x / max(8, w / 14) + phase)) for x in range(0, w + 8, 8)]
        draw.line(pts, fill=colour, width=max(2, step // 7))
        y += step


def beach_back(w: int, h: int) -> Image.Image:
    img = Image.new("RGBA", (w, h))
    draw = ImageDraw.Draw(img)
    horizon, shore = int(h * 0.58), int(h * 0.8)
    for y in range(horizon):  # dusk sky
        draw.line((0, y, w, y), fill=lerp((21, 15, 30), (104, 44, 34), (y / horizon) ** 1.6))
    sun_r, sun_x = int(w * 0.13), int(w * 0.8)
    for ring, colour in ((2.2, (150, 60, 30, 70)), (1.6, (210, 90, 30, 90))):
        r = int(sun_r * ring)
        glow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        ImageDraw.Draw(glow).ellipse((sun_x - r, horizon - r, sun_x + r, horizon + r), fill=colour)
        img = Image.alpha_composite(img, glow.filter(ImageFilter.GaussianBlur(sun_r * 0.35)))
    draw = ImageDraw.Draw(img)
    draw.ellipse((sun_x - sun_r, horizon - sun_r, sun_x + sun_r, horizon + sun_r), fill=YELLOW)
    for y in range(horizon, shore):  # sea
        draw.line((0, y, w, y), fill=lerp(SEA_DEEP, SEA, (y - horizon) / (shore - horizon)))
    waves(draw, w, horizon + 4, shore - 6, 3, (40, 122, 124), max(10, h // 40))
    for i in range(6):  # sun's reflection
        y = horizon + 8 + i * max(8, h // 50)
        half = int(sun_r * (0.9 - i * 0.12))
        draw.line((sun_x - half, y, sun_x + half, y), fill=(*ORANGE, 255), width=max(2, h // 160))
    for y in range(shore, h):  # sand
        draw.line((0, y, w, y), fill=lerp(SAND, SAND_DARK, (y - shore) / (h - shore)))
    draw.line([(x, shore + 3 * math.sin(x / 23)) for x in range(0, w + 6, 6)], fill=FOAM, width=max(3, h // 120))
    img = grain(img, w * h // 90, 7)
    # Text sits on the left: shade it so light text always reads well.
    shade = Image.new("RGBA", (w, h))
    sd = ImageDraw.Draw(shade)
    for x in range(w):
        sd.line((x, 0, x, h), fill=(8, 6, 12, int(170 * max(0.0, 1 - x / (w * 0.85)) ** 1.2)))
    return Image.alpha_composite(img, shade).convert("RGB")


def welcome_panel(w: int, h: int, crab: Image.Image) -> Image.Image:
    img = Image.new("RGBA", (w, h), (*YELLOW, 255))
    draw = ImageDraw.Draw(img)
    sea_top, sand_top = int(h * 0.7), int(h * 0.82)
    for y in range(sea_top, sand_top):
        draw.line((0, y, w, y), fill=lerp(SEA, SEA_DEEP, (y - sea_top) / (sand_top - sea_top)))
    waves(draw, w, sea_top + 2, sand_top - 3, 11, (52, 140, 140), max(8, h // 45))
    for y in range(sand_top, h):
        draw.line((0, y, w, y), fill=lerp(SAND, SAND_DARK, (y - sand_top) / (h - sand_top)))
    draw.line([(x, sand_top + 3 * math.sin(x / 11)) for x in range(0, w + 4, 4)], fill=FOAM, width=max(2, h // 160))
    # The crab, standing where sea meets sand.
    cw = int(w * 0.92)
    ch = int(crab.height * cw / crab.width)
    scaled = crab.resize((cw, ch), Image.LANCZOS)
    img.alpha_composite(scaled, ((w - cw) // 2, sand_top - int(ch * 0.86)))
    img = grain(img, w * h // 60, 13)
    draw = ImageDraw.Draw(img)
    font = ImageFont.truetype(str(FONT), max(12, int(w * 0.2)))
    text = "CLIPZZZ"
    box = draw.textbbox((0, 0), text, font=font)
    tx, ty = (w - (box[2] - box[0])) // 2, int(h * 0.05)
    draw.text((tx + max(1, w // 120), ty + max(1, w // 120)), text, font=font, fill=ORANGE)
    draw.text((tx, ty), text, font=font, fill=INK)
    return img.convert("RGB")


def small_tile(size: int) -> Image.Image:
    logo = Image.open(LOGO).convert("RGB")
    m = int(logo.width * 0.04)
    tile = logo.crop((m, m, logo.width - m, logo.height - m)).resize((size, size), Image.LANCZOS).convert("RGBA")
    mask = Image.new("L", (size * 4, size * 4), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, size * 4 - 1, size * 4 - 1), radius=size * 4 // 5, fill=255)
    tile.putalpha(mask.resize((size, size), Image.LANCZOS))
    return tile


def strip(w: int, h: int) -> Image.Image:
    img = Image.new("RGBA", (w, h))
    draw = ImageDraw.Draw(img)
    shore = int(h * 0.42)
    for y in range(shore):
        draw.line((0, y, w, y), fill=lerp(SEA_DEEP, SEA, y / shore))
    waves(draw, w, 4, shore - 4, 5, (46, 132, 132), max(10, h // 7))
    for y in range(shore, h):
        draw.line((0, y, w, y), fill=lerp(SAND, SAND_DARK, (y - shore) / (h - shore)))
    draw.line([(x, shore + 4 * math.sin(x / 17)) for x in range(0, w + 6, 6)], fill=FOAM, width=max(3, h // 40))
    rnd = random.Random(21)
    for _ in range(9):  # shells and pebbles
        x, y = rnd.randrange(w), rnd.randrange(shore + h // 6, h - 8)
        r = rnd.randint(h // 40, h // 22)
        draw.ellipse((x - r, y - r // 2, x + r, y + r // 2), fill=rnd.choice(((250, 226, 190), (205, 140, 70), INK)))
    radius = h // 6
    img = grain(img, w * h // 50, 17)
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, w - 1, h - 1), radius=radius, fill=255)
    img.putalpha(mask)
    return img


def walk_frames(crab: Image.Image, height: int) -> list[Image.Image]:
    base = crab.resize((int(crab.width * height / crab.height), height), Image.LANCZOS)
    frames = []
    for angle, bob in ((-4, 0), (0, -0.05), (4, 0), (0, -0.03)):
        canvas = Image.new("RGBA", (int(base.width * 1.12), int(height * 1.12)), (0, 0, 0, 0))
        turned = base.rotate(angle, resample=Image.BICUBIC, expand=False)
        canvas.alpha_composite(turned, ((canvas.width - base.width) // 2, canvas.height - base.height + int(bob * height) - int(height * 0.04)))
        frames.append(canvas)
    return frames


def main() -> None:
    crab = crab_cutout()
    for w in (720, 1080, 1440):
        beach_back(w, w * 3 // 4).save(HERE / f"wizard-back-{w}.png", optimize=True)
    for w in (202, 303, 404):
        welcome_panel(w, int(w * 386 / 202), crab).save(HERE / f"wizard-image-{w}.png", optimize=True)
    for s in (58, 87, 116):
        small_tile(s).save(HERE / f"wizard-small-{s}.png", optimize=True)
    strip(960, 220).save(HERE / "crab-strip.png", optimize=True)
    for i, frame in enumerate(walk_frames(crab, 150)):
        frame.save(HERE / f"crab-walk-{i}.png", optimize=True)
    print("crab frame size:", walk_frames(crab, 150)[0].size)


if __name__ == "__main__":
    main()
