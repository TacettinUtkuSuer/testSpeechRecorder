"""Kayıt sırasında Windows'un uyku moduna geçmesini engeller.

SetThreadExecutionState iş parçacığına bağlıdır: ES_CONTINUOUS bayrağı, çağıran iş
parçacığı yaşadığı sürece geçerlidir. Bu yüzden kayıt iş parçacığının içinden çağrılır.
"""

from __future__ import annotations

import logging
import sys

log = logging.getLogger(__name__)

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
ES_AWAYMODE_REQUIRED = 0x00000040


def prevent_sleep() -> None:
    if sys.platform != "win32":
        return
    try:
        import ctypes

        fn = ctypes.windll.kernel32.SetThreadExecutionState
        fn.restype = ctypes.c_uint
        res = fn(ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_AWAYMODE_REQUIRED)
        if res == 0:
            # Away mode desteklenmeyen sistemlerde yalnızca SYSTEM_REQUIRED dene
            fn(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)
        log.info("Uyku modu engellendi")
    except Exception:
        log.exception("Uyku modu engellenemedi")


def allow_sleep() -> None:
    if sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS)
        log.info("Uyku modu engeli kaldırıldı")
    except Exception:
        log.exception("Uyku modu engeli kaldırılamadı")
