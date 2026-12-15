"""Windows sistem tepsisi (System Tray) ikonu ve menüsü."""

from __future__ import annotations

import logging
import threading
import time
from typing import Callable

log = logging.getLogger(__name__)


def make_icon_image(recording: bool, size: int = 64):
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    s = size / 64
    d.rounded_rectangle([2 * s, 2 * s, 62 * s, 62 * s], radius=14 * s, fill=(22, 30, 46, 255))
    # mikrofon
    d.rounded_rectangle([24 * s, 10 * s, 40 * s, 38 * s], radius=8 * s, fill=(236, 240, 245, 255))
    d.arc([16 * s, 20 * s, 48 * s, 46 * s], start=0, end=180, fill=(236, 240, 245, 255), width=max(2, int(4 * s)))
    d.line([32 * s, 46 * s, 32 * s, 54 * s], fill=(236, 240, 245, 255), width=max(2, int(4 * s)))
    d.line([22 * s, 54 * s, 42 * s, 54 * s], fill=(236, 240, 245, 255), width=max(2, int(4 * s)))
    dot = (239, 68, 68, 255) if recording else (46, 212, 122, 255)
    d.ellipse([44 * s, 40 * s, 62 * s, 58 * s], fill=dot, outline=(22, 30, 46, 255), width=max(1, int(2 * s)))
    return img


class Tray:
    def __init__(self, title: str, status_text: Callable[[], str], is_recording: Callable[[], bool],
                 on_open: Callable[[], None], on_open_folder: Callable[[], None], on_quit: Callable[[], None]) -> None:
        self.title = title
        self.status_text = status_text
        self.is_recording = is_recording
        self.on_open = on_open
        self.on_open_folder = on_open_folder
        self.on_quit = on_quit
        self._icon = None
        self._last_rec: bool | None = None
        self._stop = threading.Event()

    def refresh(self) -> None:
        icon = self._icon
        if icon is None:
            return
        try:
            rec = self.is_recording()
            if rec != self._last_rec:
                icon.icon = make_icon_image(rec)
                self._last_rec = rec
            icon.title = f"{self.title} — {self.status_text()}"[:127]
            icon.update_menu()
        except Exception:
            log.debug("Tray güncellenemedi", exc_info=True)

    def _refresher(self) -> None:
        while not self._stop.wait(2.0):
            self.refresh()

    def notify(self, message: str) -> None:
        try:
            if self._icon is not None:
                self._icon.notify(message, self.title)
        except Exception:
            pass

    def run(self) -> None:
        """Ana iş parçacığında çalışır; Çıkış seçilene kadar bloklar."""
        import pystray

        def _quit(icon, _item):
            self.on_quit()

        menu = pystray.Menu(
            pystray.MenuItem("Arayüzü Aç", lambda i, it: self.on_open(), default=True),
            pystray.MenuItem("Kayıt Klasörünü Aç", lambda i, it: self.on_open_folder()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(lambda item: self.status_text(), None, enabled=False),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Çıkış", _quit),
        )
        self._icon = pystray.Icon("TestLoglayici", make_icon_image(False), self.title, menu)
        threading.Thread(target=self._refresher, name="tray-refresh", daemon=True).start()
        self._icon.run()
        self._stop.set()

    def stop(self) -> None:
        self._stop.set()
        if self._icon is not None:
            try:
                self._icon.stop()
            except Exception:
                pass


def wait_forever(stop_event: threading.Event) -> None:
    """Tray kullanılamazsa (ör. masaüstü oturumu yok) yedek bekleme."""
    while not stop_event.is_set():
        time.sleep(0.5)
