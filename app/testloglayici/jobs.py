"""Ana süreçteki arka plan işleri: analiz kuyruğu, model indirme, ses tanıtma.

Ağır işlerin hepsi ALT SÜREÇTE çalışır (BELOW_NORMAL öncelik, penceresiz):
analiz sürerken yeni bir kayıt başlatılsa bile ses kaydı aksamaz.
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from . import config, paths, store
from .jsonio import read_json, write_json

log = logging.getLogger(__name__)

_IS_WIN = sys.platform == "win32"
CREATE_NO_WINDOW = 0x08000000
BELOW_NORMAL_PRIORITY_CLASS = 0x00004000


def _python() -> str:
    # Penceresiz çalışmada sys.executable zaten pythonw.exe'dir
    return sys.executable


def spawn(args: list[str], low_priority: bool = True) -> subprocess.Popen:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(paths.APP_DIR) + os.pathsep + env.get("PYTHONPATH", "")
    env["PYTHONIOENCODING"] = "utf-8"
    flags = 0
    if _IS_WIN:
        flags |= CREATE_NO_WINDOW
        if low_priority:
            flags |= BELOW_NORMAL_PRIORITY_CLASS
    kwargs: dict[str, Any] = {}
    if not _IS_WIN and low_priority:
        kwargs["preexec_fn"] = lambda: os.nice(5)
    return subprocess.Popen(
        [_python(), *args],
        cwd=str(paths.APP_DIR),
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=flags,
        **kwargs,
    )


class AnalysisManager:
    """Kayıtları sırayla analiz eder. Durum test.json'da tutulur (kalıcı kuyruk)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self._current: Path | None = None
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread = threading.Thread(target=self._run, name="analysis-manager", daemon=True)

    def start(self) -> None:
        self._reset_stale()
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        with self._lock:
            p = self._proc
        if p is not None and p.poll() is None:
            log.info("Uygulama kapanıyor: analiz durduruluyor (sonraki açılışta kaldığı yerden devam eder)")
            p.terminate()
            try:
                p.wait(timeout=10)
            except subprocess.TimeoutExpired:
                p.kill()

    def kick(self) -> None:
        self._wake.set()

    def current(self) -> str | None:
        with self._lock:
            return self._current.name if self._current else None

    def progress(self, test_dir: Path) -> dict[str, Any] | None:
        return read_json(test_dir / store.WORK_DIR / "durum.json", default=None)

    def enqueue(self, test_dir: Path) -> None:
        test = store.load_test(test_dir)
        if not test or test.get("status") in (store.STATUS_RECORDING, store.STATUS_ANALYZING):
            return
        test["status"] = store.STATUS_RECORDED
        test["error"] = None
        store.save_test(test_dir, test)
        st = test_dir / store.WORK_DIR / "durum.json"
        if st.exists():
            try:
                st.unlink()
            except OSError:
                pass
        self.kick()

    def _reset_stale(self) -> None:
        root = config.record_dir()
        for t in store.list_tests(root):
            if t.get("status") == store.STATUS_ANALYZING:
                d = root / t["id"]
                # Önceki oturumdan kalmış (öksüz) bir işçi hâlâ çalışıyorsa sonlandır
                pid = (self.progress(d) or {}).get("pid")
                if pid:
                    try:
                        import psutil

                        p = psutil.Process(int(pid))
                        if "testloglayici.analysis.worker" in " ".join(p.cmdline()):
                            p.kill()
                            p.wait(10)
                    except Exception:
                        pass
                t["status"] = store.STATUS_RECORDED
                store.save_test(d, t)
                log.info("Yarım kalan analiz kuyruğa geri alındı: %s", d.name)

    def _next(self) -> Path | None:
        root = config.record_dir()
        queued = [t for t in store.list_tests(root) if t.get("status") == store.STATUS_RECORDED]
        if not queued:
            return None
        queued.sort(key=lambda t: t.get("start_wall") or "")
        return root / queued[0]["id"]

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                test_dir = self._next()
            except Exception:
                log.exception("Analiz kuyruğu okunamadı")
                test_dir = None
            if test_dir is None:
                self._wake.wait(10)
                self._wake.clear()
                continue
            self._analyze(test_dir)

    def _analyze(self, test_dir: Path) -> None:
        test = store.load_test(test_dir)
        if not test:
            return
        test["status"] = store.STATUS_ANALYZING
        test["analysis_started"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        store.save_test(test_dir, test)
        log.info("Analiz başlıyor: %s", test_dir.name)
        proc = spawn(["-m", "testloglayici.analysis.worker", "analyze", str(test_dir)])
        with self._lock:
            self._proc, self._current = proc, test_dir
        while proc.poll() is None:
            if self._stop.wait(1.0):
                return  # stop() süreci sonlandırır; durum 'analyzing' kalır ve açılışta kuyruğa döner
        rc = proc.returncode
        with self._lock:
            self._proc, self._current = None, None
        test = store.load_test(test_dir) or test
        if rc == 0:
            test["status"] = store.STATUS_DONE
            test["error"] = None
            log.info("Analiz bitti: %s", test_dir.name)
        else:
            st = self.progress(test_dir) or {}
            test["status"] = store.STATUS_ERROR
            test["error"] = st.get("error") or f"Analiz süreci beklenmedik şekilde sonlandı (kod {rc})"
            log.error("Analiz hatası (%s): %s", test_dir.name, test["error"])
        test["analysis_finished"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        store.save_test(test_dir, test)


class ModelDownloader:
    """Ayarlar ekranından model indirme (alt süreç)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self._name: str | None = None
        self._pfile = paths.data_dir() / "model_download.json"

    def start(self, name: str) -> None:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                raise RuntimeError("Zaten bir model indiriliyor")
            write_json(self._pfile, {"stage": "starting", "done": 0, "total": 1, "message": "Başlatılıyor"})
            self._name = name
            self._proc = spawn(["-m", "testloglayici.analysis.models", "--whisper", name, "--speaker",
                                "--progress-file", str(self._pfile)], low_priority=False)

    def status(self) -> dict[str, Any] | None:
        with self._lock:
            if self._name is None:
                return None
            st = read_json(self._pfile, default={}) or {}
            running = self._proc is not None and self._proc.poll() is None
            if not running and self._proc is not None and self._proc.returncode not in (0, None) and not st.get("error"):
                st["error"] = "İndirme başarısız"
            st.update(model=self._name, running=running)
            return st


def enroll_voice(wav: Path, timeout: float = 180) -> list[float]:
    """5 sn'lik kayıttan ses vektörü çıkarır (alt süreçte; ana süreç hafif kalır)."""
    import numpy as np

    out = wav.with_suffix(".npy")
    err = Path(str(out) + ".error")
    for f in (out, err):
        try:
            f.unlink()
        except OSError:
            pass
    proc = spawn(["-m", "testloglayici.analysis.worker", "enroll", str(wav), str(out)], low_priority=False)
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        raise RuntimeError("Ses profili oluşturma zaman aşımına uğradı")
    if proc.returncode != 0 or not out.exists():
        msg = err.read_text(encoding="utf-8") if err.exists() else "Ses profili oluşturulamadı"
        raise RuntimeError(msg)
    v = np.load(out)
    for f in (out, err, wav):
        try:
            f.unlink()
        except OSError:
            pass
    return [float(x) for x in v]
