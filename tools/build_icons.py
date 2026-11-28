"""Regenerate GUI assets without changing the existing shield/gear artwork.

Requires Pillow and PySide6 (development only):
    python tools/build_icons.py
The ICO includes Windows taskbar/DPI sizes; Qt resources also provide a
512px PNG fallback even when a packager forgets external data files.
"""

import shutil
import subprocess
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
GUI = ROOT / "src" / "prefixopt" / "gui"
ICO_SIZES = (16, 20, 24, 32, 40, 48, 56, 64, 80, 96, 128, 256)


def main():
    image = Image.open(ROOT / "static" / "prefixopt-icon-source.png").convert("RGBA")
    # The original ICO has large transparent margins and almost-transparent
    # stray pixels. Determine the meaningful artwork bounds, not those specks.
    alpha = image.getchannel("A")
    meaningful = alpha.point(lambda value: 255 if value > 8 else 0).getbbox()
    if meaningful is None:
        raise ValueError("The icon artwork is empty")
    left, top, right, bottom = meaningful
    crop = image.crop((max(0, left - 2), max(0, top - 2),
                       min(image.width, right + 2), min(image.height, bottom + 2)))
    crop.putalpha(crop.getchannel("A").point(lambda value: value if value > 8 else 0))
    # Fill 94% of the long edge while preserving the shield's proportions.
    scale = 480 / max(crop.size)
    crop = crop.resize((round(crop.width * scale), round(crop.height * scale)),
                       Image.Resampling.LANCZOS)
    master = Image.new("RGBA", (512, 512))
    master.alpha_composite(crop, ((512 - crop.width) // 2, (512 - crop.height) // 2))
    master.save(GUI / "icon.png", optimize=True)
    master.save(GUI / "icon.ico", format="ICO", sizes=[(size, size) for size in ICO_SIZES])
    compiler = shutil.which("pyside6-rcc")
    if compiler is None:
        raise RuntimeError("Install PySide6 to regenerate the embedded icon resources")
    subprocess.run([compiler, "--compress-algo", "zlib", str(GUI / "resources.qrc"),
                    "-o", str(GUI / "resources_rc.py")], check=True)
    print("Generated icon.ico, icon.png and resources_rc.py")


if __name__ == "__main__":
    main()
