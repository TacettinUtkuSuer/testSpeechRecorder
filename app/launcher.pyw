"""Test Loglayıcı başlatıcısı — kuruluma gömülü Python ile (pythonw.exe, konsolsuz) çalışır.

YALNIZCA standart kütüphane kullanır, çünkü ilk açılışta henüz sanal ortam yoktur.

1. stdout/stderr'i log dosyasına yönlendirir (konsolsuz çökme koruması).
2. Uygulama zaten açıksa yalnızca arayüzü tarayıcıda açar.
3. Donanımı tarar (nvidia-smi). Sanal ortam yoksa/eskiyse ilk kurulum ekranını
   gösterir: %LOCALAPPDATA%\\TestLoglayici\\venv içine uv ile kurulum + model indirme.
4. Asıl uygulamayı sanal ortamın pythonw.exe'si ile başlatır ve çıkar.

Kullanım: pythonw.exe launcher.pyw [--autostart]
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(APP_DIR))

from testloglayici import logsetup  # noqa: E402

log = logsetup.setup("launcher")

from testloglayici import __version__, config, hardware, paths  # noqa: E402
from testloglayici.jsonio import write_json  # noqa: E402
from testloglayici.singleinstance import APP_MUTEX, LAUNCHER_MUTEX, InstanceLock  # noqa: E402

DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_NO_WINDOW = 0x08000000


def message_box(text: str) -> None:
    if sys.platform == "win32":
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, text, "Test Loglayıcı", 0x00040010)
    else:
        log.error(text)


def app_responding(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/ping", timeout=1.5) as r:
            return b"TestLoglayici" in r.read(200)
    except Exception:
        return False


def open_ui(port: int) -> None:
    try:
        webbrowser.open(f"http://localhost:{port}/")
    except Exception:
        log.exception("Tarayıcı açılamadı")


def launch_app(no_browser: bool) -> None:
    py = paths.venv_python(windowed=True)
    env = dict(os.environ)
    env["PYTHONPATH"] = str(APP_DIR)
    env.pop("PYTHONHOME", None)
    args = [str(py), "-m", "testloglayici"]
    if no_browser:
        args.append("--no-browser")
    kwargs = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW
    else:
        kwargs["start_new_session"] = True
    subprocess.Popen(args, cwd=str(APP_DIR), env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, close_fds=True, **kwargs)
    log.info("Uygulama başlatıldı: %s", " ".join(args))


def main() -> int:
    autostart = "--autostart" in sys.argv
    log.info("Başlatıcı v%s (python %s, autostart=%s)", __version__, sys.version.split()[0], autostart)
    cfg = config.apply_install_info()
    port = int(cfg.get("port") or config.DEFAULT_PORT)

    # Uygulama zaten açık mı?
    if app_responding(port):
        if not autostart:
            open_ui(port)
        return 0
    probe = InstanceLock(APP_MUTEX)
    if not probe.acquire():
        # Uygulama açılıyor; hazır olmasını bekle
        for _ in range(60):
            if app_responding(port):
                break
            time.sleep(0.5)
        if not autostart:
            open_ui(port)
        return 0
    probe.release()

    launcher_lock = InstanceLock(LAUNCHER_MUTEX)
    if not launcher_lock.acquire():
        log.info("Başka bir başlatıcı zaten çalışıyor")
        if not autostart:
            open_ui(port)
        return 0

    try:
        hw = hardware.detect_nvidia()
        write_json(paths.data_dir() / "hardware.json", hw)
        log.info("Donanım: %s", hw.get("reason"))

        from testloglayici import bootstrap

        if bootstrap.environment_ok(hw):
            launch_app(no_browser=autostart)
            return 0

        # ------------------------------------------------ ilk kurulum / güncelleme
        log.info("Ortam kurulumu gerekiyor")
        setup = bootstrap.Setup(hw)
        try:
            httpd = bootstrap.serve(setup, port)
        except OSError as exc:
            message_box(
                f"Kurulum ekranı {port} portunda açılamadı ({exc}).\n\n"
                "Port başka bir program tarafından kullanılıyor olabilir. Kurulumu tekrar çalıştırıp "
                "farklı bir port seçin."
            )
            return 1
        open_ui(port)
        setup.run()  # tamamlanana kadar bekler (hata olursa kullanıcı 'Tekrar Dene' der)
        time.sleep(1.5)  # sayfanın 'tamamlandı' durumunu görmesi için
        httpd.shutdown()
        httpd.server_close()
        launch_app(no_browser=True)  # tarayıcı zaten açık; sayfa kendini yenileyecek
        return 0
    except Exception as exc:
        log.exception("Başlatıcı hatası")
        message_box(f"Test Loglayıcı başlatılamadı:\n{exc}\n\nAyrıntılar: {paths.logs_dir() / 'launcher.log'}")
        return 1
    finally:
        launcher_lock.release()


if __name__ == "__main__":
    sys.exit(main())
