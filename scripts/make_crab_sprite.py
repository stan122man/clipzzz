"""Draws the little crab that walks along Clipzzz's top bar, from the crab logo.

    .venv\\Scripts\\python.exe scripts\\make_crab_sprite.py

Writes frontend/src/assets/branding/crab-walk.png: four walking poses side by side
(a sideways scuttle: lean, step, lean the other way, step). Frames are drawn at
2.5x the size shown so the crab stays sharp on high-DPI screens. Run it again
after changing the logo.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

from PIL import Image

REPO = Path(__file__).resolve().parents[1]
OUT = REPO / "frontend" / "src" / "assets" / "branding" / "crab-walk.png"
FRAME_HEIGHT = 64  # shown at about 26 px
POSES = ((-7, 0.0), (0, -0.07), (7, 0.0), (0, -0.04))  # (lean in degrees, hop as a share of height)


def _installer_art():
    spec = importlib.util.spec_from_file_location("installer_art", REPO / "installer" / "art" / "make_installer_art.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def frames(crab: Image.Image, height: int) -> list[Image.Image]:
    body = int(height * 0.86)
    base = crab.resize((round(crab.width * body / crab.height), body), Image.LANCZOS)
    width = round(base.width * 1.16)
    out = []
    for angle, hop in POSES:
        canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        # Lean around the feet so the legs stay on the ground.
        leaned = base.rotate(angle, resample=Image.BICUBIC, expand=True, center=(base.width / 2, base.height))
        x = (width - leaned.width) // 2
        y = height - leaned.height + round(hop * height) - 1
        canvas.alpha_composite(leaned, (x, max(0, y)) if y >= 0 else (x, 0))
        out.append(canvas)
    return out


def main() -> None:
    crab = _installer_art().crab_cutout()
    poses = frames(crab, FRAME_HEIGHT)
    sheet = Image.new("RGBA", (poses[0].width * len(poses), FRAME_HEIGHT), (0, 0, 0, 0))
    for i, pose in enumerate(poses):
        sheet.alpha_composite(pose, (i * pose.width, 0))
    OUT.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(OUT, optimize=True)
    print(f"{OUT.relative_to(REPO)}: {len(poses)} frames of {poses[0].width}x{FRAME_HEIGHT}")


if __name__ == "__main__":
    main()
