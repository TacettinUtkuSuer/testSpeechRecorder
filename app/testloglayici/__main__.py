"""Uygulama giriş noktası: python -m testloglayici [--no-browser]

Sanal ortamın pythonw.exe'si ile (konsolsuz) başlatıcı tarafından çalıştırılır.
"""

from __future__ import annotations

# 1) HER ŞEYDEN ÖNCE: konsolsuz çalışmada stdout/stderr'i log dosyasına yönlendir.
from . import logsetup

log = logsetup.setup("app")

import argparse  # noqa: E402
import os  # noqa: E402
import sys  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
import webbrowser  # noqa: E402

from . import APP_TITLE, __version__, config, hardware, paths  # noqa: E402
from .jsonio import write_json  # noqa: E402
from .singleinstance import APP_MUTEX, InstanceLock  # noqa: E402


def message_box(text: str, title: str = APP_TITLE, yes_no: bool = False) -> bool:
    if sys.platform == "win32":
        import ctypes

        flags = 0x00040000 | (0x00000004 | 0x00000030 if yes_no else 0x00000040)  # TOPMOST
        return ctypes.windll.user32.MessageBoxW(None, text, title, flags) in (1, 6)
    log.warning("%s: %s", title, text)
    return True


def open_ui(port: int) -> None:
    try:
        webbrowser.open(f"http://localhost:{port}/")
    except Exception:
        log.exception("Tarayıcı açılamadı")


def _memory_monitor(stop: threading.Event) -> None:
    """Bellek kullanımını 10 dakikada bir loglar (şişme olmadığının kanıtı)."""
    try:
        import psutil

        proc = psutil.Process()
        while not stop.wait(600):
            rss = proc.memory_info().rss / (1024 * 1024)
            log.info("Bellek (RSS): %.1f MB, iş parçacığı: %d", rss, threading.active_count())
    except Exception:
        log.debug("Bellek izleme kapalı", exc_info=True)


def _detect_hardware() -> None:
    try:
        hw = hardware.detect_nvidia()
        write_json(paths.data_dir() / "hardware.json", hw)
        log.info("Donanım: %s", hw.get("reason"))
    except Exception:
        log.exception("Donanım taraması başarısız")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-browser", action="store_true")
    args, _ = ap.parse_known_args()

    log.info("=== %s v%s başlıyor (pid %d, python %s) ===", APP_TITLE, __version__, os.getpid(), sys.version.split()[0])
    cfg = config.apply_install_info()
    port = int(cfg.get("port") or config.DEFAULT_PORT)

    lock = InstanceLock(APP_MUTEX)
    if not lock.acquire():
        log.info("Uygulama zaten çalışıyor; arayüz açılıyor")
        if not args.no_browser:
            open_ui(port)
        return 0

    import uvicorn

    from .core import Core
    from .server import create_app, open_in_explorer

    core = Core()
    core.start()
    threading.Thread(target=_detect_hardware, name="hw-detect", daemon=True).start()

    app = create_app(core)
    uv_cfg = uvicorn.Config(
        app, host="0.0.0.0", port=port, log_config=None, access_log=False,
        timeout_graceful_shutdown=3, lifespan="off", ws="none",
    )
    server = uvicorn.Server(uv_cfg)
    server_thread = threading.Thread(target=server.run, name="uvicorn", daemon=True)
    server_thread.start()
    for _ in range(100):
        if server.started or not server_thread.is_alive():
            break
        time.sleep(0.1)
    if not server.started:
        log.error("Web sunucusu %d portunda başlatılamadı", port)
        core.shutdown()
        message_box(
            f"Web sunucusu {port} portunda başlatılamadı.\n\n"
            "Bu port başka bir program tarafından kullanılıyor olabilir. Kurulumu tekrar çalıştırıp "
            "farklı bir port seçebilir veya config.json dosyasındaki 'port' değerini değiştirebilirsiniz:\n"
            f"{paths.config_file()}"
        )
        lock.release()
        return 1
    log.info("Arayüz hazır: http://localhost:%d (ağdan erişime açık)", port)

    stop_event = threading.Event()
    threading.Thread(target=_memory_monitor, args=(stop_event,), name="mem-monitor", daemon=True).start()

    if not args.no_browser and cfg.get("open_browser_on_start", True):
        open_ui(port)

    from .tray import Tray, wait_forever
    from .winevents import WindowsEvents

    tray: Tray | None = None
    quitting = threading.Event()

    def status_text() -> str:
        st = core.recording_status()
        if st:
            el = int(st["elapsed"])
            return f"KAYIT: {st['name']} ({el // 3600:02d}:{el % 3600 // 60:02d}:{el % 60:02d})"
        cur = core.analysis.current()
        if cur:
            return "Analiz ediliyor..."
        return "Hazır"

    def do_quit() -> None:
        if quitting.is_set():
            return
        if core.recording and not message_box(
            "Kayıt devam ediyor.\n\nKaydı güvenli şekilde durdurup uygulamadan çıkmak istiyor musunuz?",
            yes_no=True,
        ):
            return
        quitting.set()
        stop_event.set()
        try:
            core.shutdown()
        finally:
            server.should_exit = True
            if tray is not None:
                tray.stop()

    def session_end() -> None:
        # Windows kapanıyor: kaydı bitir ve dosyaları kapat (analiz sonraki açılışta)
        core.shutdown()

    def hotkey() -> None:
        bm = core.bookmark()
        if tray is not None:
            tray.notify(f"İşaretçi #{bm['index']} bırakıldı ({bm['clock']})")

    win = WindowsEvents(on_hotkey=hotkey, is_recording=lambda: core.recording, on_session_end=session_end)
    win.start()

    try:
        tray = Tray(
            f"{APP_TITLE} v{__version__}", status_text, lambda: core.recording,
            on_open=lambda: open_ui(port),
            on_open_folder=lambda: open_in_explorer(config.record_dir()),
            on_quit=do_quit,
        )
        core.listeners.append(tray.refresh)
        tray.run()
    except Exception:
        log.exception("Sistem tepsisi ikonu oluşturulamadı; ikon olmadan devam ediliyor")
        tray = None
        try:
            wait_forever(quitting)
        except KeyboardInterrupt:
            pass

    if not quitting.is_set():
        do_quit()
    win.stop()
    server_thread.join(timeout=10)
    lock.release()
    log.info("=== Uygulama kapandı ===")
    return 0


if __name__ == "__main__":
    sys.exit(main())
