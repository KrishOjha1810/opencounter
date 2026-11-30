"""Builds the Android launcher icons and splash screens from the PWA icons.

Run from the repo root with any Python that has Pillow:
    .venv/bin/python mobile/scripts/make_icons.py

No npm asset tool needed, and it only rewrites files Capacitor already made.
"""
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "app" / "web" / "app"
RES = ROOT / "mobile" / "android" / "app" / "src" / "main" / "res"
GREEN = (0x1D, 0x6B, 0x54, 255)

# legacy icon is 48dp, adaptive foreground is 108dp
DENSITY = {"mdpi": 1, "hdpi": 1.5, "xhdpi": 2, "xxhdpi": 3, "xxxhdpi": 4}


def rounded(img: Image.Image, size: int, radius: float) -> Image.Image:
    img = img.resize((size, size), Image.LANCZOS)
    mask = Image.new("L", (size * 4, size * 4), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (0, 0, size * 4 - 1, size * 4 - 1), radius=int(size * 4 * radius), fill=255)
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    out.paste(img, (0, 0), mask.resize((size, size), Image.LANCZOS))
    return out


def foreground(maskable: Image.Image, size: int) -> Image.Image:
    # A maskable icon keeps its art inside the middle 80%. Android only promises
    # the middle 66dp of 108dp, so shrink the whole icon until those line up.
    inner = round(size * (66 / 108) / 0.8)
    art = maskable.resize((inner, inner), Image.LANCZOS)
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    off = (size - inner) // 2
    out.paste(art, (off, off))
    return out


def main() -> None:
    icon = Image.open(SRC / "icon-512.png").convert("RGBA")
    maskable = Image.open(SRC / "icon-maskable.png").convert("RGBA")

    for name, k in DENSITY.items():
        d = RES / f"mipmap-{name}"
        d.mkdir(parents=True, exist_ok=True)
        legacy = round(48 * k)
        rounded(icon, legacy, 0.18).save(d / "ic_launcher.png")
        rounded(icon, legacy, 0.5).save(d / "ic_launcher_round.png")
        foreground(maskable, round(108 * k)).save(d / "ic_launcher_foreground.png")

    (RES / "values" / "ic_launcher_background.xml").write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n<resources>\n'
        '    <color name="ic_launcher_background">#1D6B54</color>\n</resources>\n')

    # splash: plain green with the mark in the middle, same sizes Capacitor made
    for png in RES.glob("drawable*/splash.png"):
        w, h = Image.open(png).size
        side = int(min(w, h) * 0.45)
        out = Image.new("RGBA", (w, h), GREEN)
        mark = icon.resize((side, side), Image.LANCZOS)
        out.paste(mark, ((w - side) // 2, (h - side) // 2))
        out.convert("RGB").save(png)

    print("icons and splash written under", RES)


if __name__ == "__main__":
    main()
