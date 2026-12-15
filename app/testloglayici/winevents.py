"""Windows sistem olayları (gizli pencere + mesaj döngüsü, ctypes):

* Global kısayol Ctrl+Alt+B: tarayıcı arka planda olsa bile işaretçi bırakır.
* Kapatma/yeniden başlatma: kayıt sürerken "Kayıt devam ediyor" gerekçesiyle
  kapatmayı bekletmeye çalışır; kullanıcı yine de kapatırsa kaydı düzgünce bitirip
  dosyaları kapatır (WAV başlıkları sağlam kalır).
"""

from __future__ import annotations

import logging
import sys
import threading
from typing import Callable

log = logging.getLogger(__name__)

WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_QUERYENDSESSION = 0x0011
WM_ENDSESSION = 0x0016
WM_HOTKEY = 0x0312
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_NOREPEAT = 0x4000
VK_B = 0x42
HOTKEY_ID = 0xB00C


class WindowsEvents:
    def __init__(self, on_hotkey: Callable[[], None], is_recording: Callable[[], bool],
                 on_session_end: Callable[[], None]) -> None:
        self.on_hotkey = on_hotkey
        self.is_recording = is_recording
        self.on_session_end = on_session_end
        self.hotkey_ok = False
        self._hwnd = None
        self._thread: threading.Thread | None = None
        self._wndproc_ref = None  # GC'nin geri çağırmayı silmesini önle

    def start(self) -> None:
        if sys.platform != "win32":
            return
        self._thread = threading.Thread(target=self._run, name="win-events", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        if self._hwnd:
            try:
                import ctypes

                ctypes.windll.user32.PostMessageW(self._hwnd, WM_CLOSE, 0, 0)
            except Exception:
                pass

    def _run(self) -> None:
        try:
            self._loop()
        except Exception:
            log.exception("Windows olay döngüsü hatası")

    def _loop(self) -> None:
        import ctypes
        import winsound
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        LRESULT = ctypes.c_ssize_t
        WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

        class WNDCLASSEXW(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.UINT), ("style", wintypes.UINT), ("lpfnWndProc", WNDPROC),
                ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE),
                ("hIcon", wintypes.HICON), ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
                ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR), ("hIconSm", wintypes.HICON),
            ]

        user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user32.DefWindowProcW.restype = LRESULT
        user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
        user32.RegisterClassExW.restype = wintypes.ATOM
        user32.CreateWindowExW.argtypes = [
            wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_int, ctypes.c_int,
            ctypes.c_int, ctypes.c_int, wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
        ]
        user32.CreateWindowExW.restype = wintypes.HWND
        user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
        user32.RegisterHotKey.restype = wintypes.BOOL
        user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
        user32.GetMessageW.restype = ctypes.c_int
        user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
        user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
        user32.DispatchMessageW.restype = LRESULT
        user32.DestroyWindow.argtypes = [wintypes.HWND]
        user32.PostQuitMessage.argtypes = [ctypes.c_int]
        user32.ShutdownBlockReasonCreate.argtypes = [wintypes.HWND, wintypes.LPCWSTR]
        user32.ShutdownBlockReasonDestroy.argtypes = [wintypes.HWND]
        kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        kernel32.GetModuleHandleW.restype = wintypes.HMODULE
        # Kapatma sırasında bizden önce kapatılmamak için önceliği yükselt
        try:
            kernel32.SetProcessShutdownParameters(0x3FF, 0)
        except Exception:
            pass

        def wndproc(hwnd, msg, wparam, lparam):
            try:
                if msg == WM_HOTKEY and wparam == HOTKEY_ID:
                    try:
                        self.on_hotkey()
                        winsound.MessageBeep(0x00000040)  # MB_ICONINFORMATION
                    except Exception as exc:
                        log.info("Kısayol: %s", exc)
                        winsound.MessageBeep(0x00000010)
                    return 0
                if msg == WM_QUERYENDSESSION:
                    if self.is_recording():
                        user32.ShutdownBlockReasonCreate(hwnd, "Test kaydı devam ediyor. Önce kaydı durdurun.")
                        log.warning("Windows kapatma isteği: kayıt sürdüğü için bekletme istendi")
                        return 0
                    return 1
                if msg == WM_ENDSESSION:
                    if wparam:
                        log.warning("Windows kapanıyor: kayıt güvenli şekilde sonlandırılıyor")
                        try:
                            self.on_session_end()
                        except Exception:
                            log.exception("Kapanışta kayıt sonlandırılamadı")
                    else:
                        user32.ShutdownBlockReasonDestroy(hwnd)
                    return 0
                if msg == WM_CLOSE:
                    user32.DestroyWindow(hwnd)
                    return 0
                if msg == WM_DESTROY:
                    user32.PostQuitMessage(0)
                    return 0
            except Exception:
                log.exception("Pencere mesajı işlenemedi")
            return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        self._wndproc_ref = WNDPROC(wndproc)
        hinst = kernel32.GetModuleHandleW(None)
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = self._wndproc_ref
        wc.hInstance = hinst
        wc.lpszClassName = "TestLoglayiciHiddenWindow"
        if not user32.RegisterClassExW(ctypes.byref(wc)):
            log.warning("Pencere sınıfı kaydedilemedi: %s", ctypes.get_last_error())
        # Yayın mesajlarını (kapatma) alabilmesi için üst düzey, görünmez pencere
        hwnd = user32.CreateWindowExW(0, wc.lpszClassName, "Test Loglayıcı", 0, 0, 0, 0, 0,
                                      None, None, hinst, None)
        if not hwnd:
            log.error("Gizli pencere oluşturulamadı: %s", ctypes.get_last_error())
            return
        self._hwnd = hwnd
        if user32.RegisterHotKey(hwnd, HOTKEY_ID, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, VK_B):
            self.hotkey_ok = True
            log.info("Global kısayol kaydedildi: Ctrl+Alt+B (işaretçi)")
        else:
            log.warning("Ctrl+Alt+B kısayolu başka bir program tarafından kullanılıyor")

        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        if self.hotkey_ok:
            user32.UnregisterHotKey(hwnd, HOTKEY_ID)
