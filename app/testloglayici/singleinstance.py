"""Tek örnek (single instance) kilidi — yalnızca standart kütüphane.

Windows'ta adlandırılmış mutex kullanılır; kurulum sihirbazı (Inno Setup AppMutex)
aynı mutex'i görerek uygulama açıkken güncellemeye başlamadan kullanıcıyı uyarır.
"""

from __future__ import annotations

import os
import sys

from . import paths

APP_MUTEX = "TestLoglayici_App"
LAUNCHER_MUTEX = "TestLoglayici_Launcher"


class InstanceLock:
    def __init__(self, name: str) -> None:
        self.name = name
        self._handle = None
        self._fh = None

    def acquire(self) -> bool:
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
            kernel32.CreateMutexW.restype = wintypes.HANDLE
            handle = kernel32.CreateMutexW(None, False, self.name)
            err = ctypes.get_last_error()
            if not handle:
                return True  # mutex oluşturulamadıysa engelleme
            if err == 183:  # ERROR_ALREADY_EXISTS
                kernel32.CloseHandle(handle)
                return False
            self._handle = handle
            return True

        import fcntl

        lock_path = paths.data_dir() / f"{self.name}.lock"
        fh = open(lock_path, "a+")
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            fh.close()
            return False
        fh.seek(0)
        fh.truncate()
        fh.write(str(os.getpid()))
        fh.flush()
        self._fh = fh
        return True

    def release(self) -> None:
        if self._handle is not None:
            import ctypes

            ctypes.windll.kernel32.CloseHandle(self._handle)
            self._handle = None
        if self._fh is not None:
            try:
                self._fh.close()
            except OSError:
                pass
            self._fh = None
