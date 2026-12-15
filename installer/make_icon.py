"""installer/assets/icon.ico dosyasını üretir (tray ikonu ile aynı çizim).

    python installer/make_icon.py
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))

from testloglayici.tray import make_icon_image  # noqa: E402

img = make_icon_image(False, size=256)
out = ROOT / "installer" / "assets" / "icon.ico"
out.parent.mkdir(parents=True, exist_ok=True)
img.save(out, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
print("yazıldı:", out)
