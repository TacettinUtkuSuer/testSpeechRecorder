"""Test Loglayıcı — mühendislik testleri için ses ve olay loglama sistemi.

Bu paketin kök modülü bilerek hafif tutulur: yalnızca standart kütüphane.
Başlatıcı (launcher.pyw) sanal ortam kurulmadan önce de bu paketi import eder.
"""

from pathlib import Path

APP_NAME = "TestLoglayici"
APP_TITLE = "Test Loglayıcı"


def _read_version() -> str:
    here = Path(__file__).resolve().parent
    # Kurulumda: {app}\VERSION ; geliştirmede: depo kökü/VERSION
    for candidate in (here.parent.parent / "VERSION", here.parent / "VERSION"):
        try:
            return candidate.read_text(encoding="utf-8").strip()
        except OSError:
            continue
    return "0.0.0"


__version__ = _read_version()
