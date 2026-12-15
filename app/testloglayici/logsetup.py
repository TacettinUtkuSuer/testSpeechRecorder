"""Penceresiz (pythonw / system tray) çalışmada çökmeyi önleyen log kurulumu.

pythonw.exe altında sys.stdout ve sys.stderr None olur; herhangi bir kütüphanenin
print() ya da tqdm çağrısı "'NoneType' object has no attribute 'write'" hatasıyla
uygulamayı çökertir. Bu modül, HER ŞEYDEN ÖNCE çağrılarak tüm çıktıyı
%LOCALAPPDATA%\\TestLoglayici\\logs\\<ad>.log dosyasına yönlendirir.
"""

from __future__ import annotations

import io
import logging
import logging.handlers
import sys
import threading

from . import paths

_configured = False


class _LoggerStream(io.TextIOBase):
    """print() çıktısını logging'e aktaran, asla hata fırlatmayan akış."""

    def __init__(self, logger: logging.Logger, level: int) -> None:
        self._logger = logger
        self._level = level
        self._buf = ""
        self._lock = threading.Lock()

    def writable(self) -> bool:  # noqa: D401
        return True

    def write(self, s) -> int:  # type: ignore[override]
        try:
            if not isinstance(s, str):
                s = str(s)
            with self._lock:
                self._buf += s
                while "\n" in self._buf:
                    line, self._buf = self._buf.split("\n", 1)
                    line = line.rstrip("\r")
                    if line.strip():
                        self._logger.log(self._level, line[:2000])
                if len(self._buf) > 8192:  # \r ile ilerleyen tqdm çubukları vb.
                    self._buf = self._buf[-1024:]
            return len(s)
        except Exception:
            return 0

    def flush(self) -> None:
        pass

    def isatty(self) -> bool:
        return False

    def fileno(self) -> int:
        raise OSError("log akışının dosya tanıtıcısı yok")


def setup(name: str, level: int = logging.INFO) -> logging.Logger:
    """Döner (rotating) log dosyasını kurar ve stdout/stderr'i ona yönlendirir."""
    global _configured
    root = logging.getLogger()
    if not _configured:
        handler: logging.Handler
        try:
            handler = logging.handlers.RotatingFileHandler(
                paths.logs_dir() / f"{name}.log",
                maxBytes=5 * 1024 * 1024,
                backupCount=3,
                encoding="utf-8",
                delay=False,
            )
        except OSError:
            handler = logging.NullHandler()
        handler.setFormatter(
            logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S")
        )
        root.handlers[:] = [handler]
        root.setLevel(level)

        # Konsol varsa (geliştirme) oraya da yaz.
        console = sys.__stderr__ if sys.__stderr__ is not None else None
        if console is not None:
            try:
                ch = logging.StreamHandler(console)
                ch.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s", "%H:%M:%S"))
                root.addHandler(ch)
            except Exception:
                pass

        sys.stdout = _LoggerStream(logging.getLogger("stdout"), logging.INFO)  # type: ignore[assignment]
        sys.stderr = _LoggerStream(logging.getLogger("stderr"), logging.WARNING)  # type: ignore[assignment]

        def _excepthook(exc_type, exc, tb):
            logging.getLogger("crash").critical("Yakalanmamış hata", exc_info=(exc_type, exc, tb))

        sys.excepthook = _excepthook

        def _thread_excepthook(args):
            logging.getLogger("crash").critical(
                "İş parçacığında yakalanmamış hata (%s)",
                getattr(args.thread, "name", "?"),
                exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
            )

        threading.excepthook = _thread_excepthook
        _configured = True
    return logging.getLogger(name)
