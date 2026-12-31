"""AGI Talkie's icon: a small orange walkie-talkie. Drawn in code, so there's no image file to keep in step.

Idle is the walkie-talkie alone. While something is happening it turns white on a coloured tile, so the
state shows in the shape as well as the colour, even at the tray's 16 pixels.
"""
from __future__ import annotations

import pathlib

from PIL import Image, ImageDraw

ORANGE, WHITE = (255, 106, 19), (255, 255, 255)
TILES = {"recording": (214, 32, 32), "transcribing": (176, 112, 0), "error": (130, 0, 160)}


def draw(state: str = "idle", size: int = 64) -> Image.Image:
    s = 1024  # draw big, then shrink: smooth edges at every size
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    u = s / 16  # one unit is one pixel of a 16-pixel tray icon

    def box(x0, y0, x1, y1, r, fill):
        d.rounded_rectangle((x0 * u, y0 * u, x1 * u - 1, y1 * u - 1), radius=r * u, fill=fill)

    tile = TILES.get(state)
    if tile:
        box(0, 0, 16, 16, 3.5, tile + (255,))
        body, hole, top, foot = WHITE + (255,), tile + (255,), 1.5, 14.5
    else:
        body, hole, top, foot = ORANGE + (255,), (0, 0, 0, 0), 0, 16
    box(4, top, 6, 8, 1, body)               # antenna
    box(9, top + 3, 11, 8, 0.6, body)        # knob
    box(3, top + 4.5, 13, foot, 1.8, body)   # case
    box(5, top + 6.5, 11, top + 8.5, 0.4, hole)     # screen
    box(5, top + 10, 11, top + 11, 0.3, hole)       # speaker slots
    box(5, top + 12, 11, top + 13, 0.3, hole) if not tile else None
    return img.resize((size, size), Image.LANCZOS)


def save_ico(path: pathlib.Path) -> pathlib.Path:
    """Write the idle icon as an .ico, for shortcuts."""
    path.parent.mkdir(parents=True, exist_ok=True)
    sizes = [16, 20, 24, 32, 48, 64, 256]
    imgs = [draw(size=n) for n in sizes]
    imgs[-1].save(path, format="ICO", sizes=[(n, n) for n in sizes], append_images=imgs[:-1])
    return path
