"""Generate the PWA icon set (run when the logo design changes)."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent.parent / "otpbot" / "webapp" / "static"

BG_TOP = (15, 23, 42)
BG_BOTTOM = (6, 10, 18)
MINT = (45, 212, 191)
BLUE = (56, 189, 248)
INK = (4, 33, 30)


def _canvas(size: int, rounded: bool) -> Image.Image:
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    for y in range(size):
        t = y / max(1, size - 1)
        color = tuple(round(BG_TOP[i] + (BG_BOTTOM[i] - BG_TOP[i]) * t) for i in range(3))
        draw.line((0, y, size, y), fill=color + (255,))
    if rounded:
        mask = Image.new("L", (size, size), 0)
        ImageDraw.Draw(mask).rounded_rectangle(
            (0, 0, size - 1, size - 1), radius=int(size * 0.22), fill=255
        )
        img.putalpha(mask)
    return img


def _lock(draw: ImageDraw.ImageDraw, size: int, scale: float) -> None:
    def point(x: float, y: float) -> tuple[float, float]:
        return ((0.5 + (x - 0.5) * scale) * size, (0.5 + (y - 0.5) * scale) * size)

    width = int(0.075 * size * scale)
    draw.arc(
        [*point(0.335, 0.215), *point(0.665, 0.635)],
        start=180,
        end=360,
        fill=MINT,
        width=width,
    )
    left, top = point(0.27, 0.50)
    right, bottom = point(0.73, 0.79)
    draw.rounded_rectangle(
        (left, top, right, bottom), radius=int(0.085 * size * scale), fill=MINT
    )
    cx, cy = point(0.5, 0.615)
    radius = 0.037 * size * scale
    draw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius), fill=INK)
    slot_left, slot_top = point(0.478, 0.615)
    slot_right, slot_bottom = point(0.522, 0.715)
    draw.rounded_rectangle(
        (slot_left, slot_top, slot_right, slot_bottom), radius=int(0.022 * size * scale), fill=INK
    )


def build(size: int, *, maskable: bool = False, rounded: bool = True) -> Image.Image:
    img = _canvas(size, rounded=rounded and not maskable)
    _lock(ImageDraw.Draw(img), size, 0.78 if maskable else 0.9)

    # Soft mint glow behind the lock for depth.
    glow = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    ImageDraw.Draw(glow).ellipse(
        (size * 0.18, size * 0.18, size * 0.82, size * 0.82),
        fill=(45, 212, 191, 26),
    )
    img = Image.alpha_composite(glow, img) if maskable else Image.alpha_composite(img, glow)
    if rounded and not maskable:
        mask = Image.new("L", (size, size), 0)
        ImageDraw.Draw(mask).rounded_rectangle(
            (0, 0, size - 1, size - 1), radius=int(size * 0.22), fill=255
        )
        img.putalpha(mask)
    return img


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    build(192).save(OUT / "icon-192.png")
    build(512).save(OUT / "icon-512.png")
    build(512, maskable=True, rounded=False).save(OUT / "icon-maskable-512.png")
    build(180, rounded=False).convert("RGB").save(OUT / "apple-touch-icon.png")
    print("icons written to", OUT)


if __name__ == "__main__":
    main()
