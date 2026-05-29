"""
Generate a simple placeholder icon.ico for the build if none exists.
Requires Pillow (already in the venv).
Run via: venv\\Scripts\\python build\\make_icon.py
"""
import os
from pathlib import Path

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:
    print("Pillow not available — skipping icon generation.")
    raise SystemExit(0)

ASSETS = Path(__file__).parent.parent / "assets"
ASSETS.mkdir(exist_ok=True)

ICO_PATH    = ASSETS / "icon.ico"
BANNER_PATH = ASSETS / "wizard_banner.bmp"   # 497×314 for Inno Setup modern wizard
ICON_PATH   = ASSETS / "wizard_icon.bmp"     # 55×58

def _make_icon():
    sizes = [256, 128, 64, 48, 32, 16]
    images = []
    for sz in sizes:
        img = Image.new("RGBA", (sz, sz), (26, 80, 139, 255))   # #1a508b
        draw = ImageDraw.Draw(img)
        # Simple camera-lens circle
        margin = sz // 6
        draw.ellipse([margin, margin, sz - margin, sz - margin],
                     outline=(255, 255, 255, 220), width=max(2, sz // 16))
        inner = sz // 3
        draw.ellipse([inner, inner, sz - inner, sz - inner],
                     fill=(255, 255, 255, 180))
        images.append(img)
    images[0].save(ICO_PATH, format="ICO", sizes=[(s, s) for s in sizes],
                   append_images=images[1:])
    print(f"Created {ICO_PATH}")

def _make_banner():
    img = Image.new("RGB", (497, 314), (26, 80, 139))
    draw = ImageDraw.Draw(img)
    draw.text((20, 130), "AI Photo Manager", fill=(255, 255, 255))
    draw.text((20, 160), "Your intelligent photo library", fill=(180, 210, 240))
    img.save(BANNER_PATH, format="BMP")
    print(f"Created {BANNER_PATH}")

def _make_wizard_icon():
    img = Image.new("RGB", (55, 58), (26, 80, 139))
    draw = ImageDraw.Draw(img)
    draw.ellipse([8, 8, 47, 50], outline=(255, 255, 255), width=3)
    draw.ellipse([18, 18, 37, 40], fill=(255, 255, 255))
    img.save(ICON_PATH, format="BMP")
    print(f"Created {ICON_PATH}")

_make_icon()
_make_banner()
_make_wizard_icon()
print("All assets generated.")
