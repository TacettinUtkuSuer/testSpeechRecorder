"""Uygulama çekirdeği: kayıt kontrolü + arka plan işleri. Web API ve tray bunu kullanır."""

from __future__ import annotations

import logging
import shutil
import threading
import time
from pathlib import Path
from typing import Any

from . import config, store
from .jobs import AnalysisManager, ModelDownloader
from .recorder import sources
from .recorder.recovery import recover_all
from .recorder.session import RecordingSession

log = logging.getLogger(__name__)


class AppError(Exception):
    """Kullanıcıya gösterilecek anlaşılır hata."""


class Core:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.session: RecordingSession | None = None
        self.last_test_id: str | None = None
        self.analysis = AnalysisManager()
        self.downloads = ModelDownloader()
        self.enrolling = False
        self.listeners: list = []  # durum değişince çağrılacak fonksiyonlar (tray ikonu vb.)
        self._watch = threading.Thread(target=self._watch_session, name="session-watch", daemon=True)

    # ---------------------------------------------------------------- yaşam döngüsü

    def start(self) -> None:
        root = config.record_dir()
        n = recover_all(root)
        if n:
            log.warning("%d yarım kalmış kayıt kurtarıldı ve analiz kuyruğuna alındı", n)
        self.analysis.start()
        self._watch.start()

    def shutdown(self) -> None:
        log.info("Kapanıyor...")
        with self._lock:
            s = self.session
        if s is not None and s.running:
            s.stop("Uygulama kapatıldı")
        self.analysis.stop()

    def _notify(self) -> None:
        for fn in list(self.listeners):
            try:
                fn()
            except Exception:
                log.exception("Dinleyici hatası")

    def _watch_session(self) -> None:
        """Kayıt kendiliğinden biterse (disk doldu vb.) analizi tetikle."""
        was_running = False
        while True:
            time.sleep(1.0)
            with self._lock:
                s = self.session
            running = s is not None and s.running
            if was_running and not running and s is not None:
                with self._lock:
                    if self.session is s:
                        self.session = None
                self.analysis.kick()
                self._notify()
            was_running = running

    # ---------------------------------------------------------------- kayıt

    @property
    def recording(self) -> bool:
        with self._lock:
            return self.session is not None and self.session.running

    def start_recording(self, name: str, device: str | None, model: str | None,
                        num_speakers: int | None = None) -> dict[str, Any]:
        name = (name or "").strip()
        if not name:
            raise AppError("Lütfen bir Test Adı girin.")
        if len(name) > 80:
            raise AppError("Test adı en fazla 80 karakter olabilir.")
        if self.enrolling:
            raise AppError("Ses tanıtma kaydı sürüyor, lütfen bitmesini bekleyin.")
        cfg = config.load()
        model = model if model in config.MODEL_CHOICES else (cfg.get("model") or "medium")
        if device in ("", None, sources.DEFAULT_DEVICE_LABEL):
            device = None
        if num_speakers is not None and not (1 <= int(num_speakers) <= 20):
            num_speakers = None
        with self._lock:
            if self.session is not None and self.session.running:
                raise AppError("Zaten devam eden bir kayıt var.")
            root = config.record_dir(cfg)
            try:
                free = shutil.disk_usage(root).free
            except OSError as exc:
                raise AppError(f"Kayıt klasörüne erişilemiyor: {root} ({exc})") from exc
            if free < 600 * 1024 * 1024:
                raise AppError("Kayıt diskinde yeterli boş alan yok (en az 600 MB gerekli).")
            test_dir = store.create_test_dir(root, name)
            session = RecordingSession(test_dir, name, device, model, num_speakers)
            try:
                session.start()
            except Exception as exc:
                log.exception("Kayıt başlatılamadı")
                shutil.rmtree(test_dir, ignore_errors=True)
                raise AppError(f"Kayıt başlatılamadı: {exc}") from exc
            self.session = session
            self.last_test_id = test_dir.name
            config.update(model=model, device=device)
        log.info("Kayıt başladı: %s (mikrofon=%s, model=%s)", test_dir.name, device or "varsayılan", model)
        self._notify()
        return session.status()

    def stop_recording(self) -> dict[str, Any]:
        with self._lock:
            s = self.session
            if s is None or not s.running:
                raise AppError("Devam eden bir kayıt yok.")
        s.stop("Kullanıcı durdurdu")
        with self._lock:
            if self.session is s:
                self.session = None
        self.analysis.kick()
        self._notify()
        return {"test_id": s.test_dir.name}

    def bookmark(self, note: str = "") -> dict[str, Any]:
        with self._lock:
            s = self.session
            if s is None or not s.running:
                raise AppError("İşaretçi için önce kaydı başlatın.")
        return s.add_bookmark(note)

    def recording_status(self) -> dict[str, Any] | None:
        with self._lock:
            s = self.session
        if s is None or not s.running:
            return None
        return s.status()

    # ---------------------------------------------------------------- ses tanıtma

    def record_enrollment(self, device: str | None, seconds: float = 5.0) -> Path:
        """Kayıt yokken seçili mikrofondan kısa bir örnek alır (16 kHz WAV)."""
        import numpy as np

        from . import paths
        from .recorder.session import _Resampler
        from .recorder.wavfile import WavWriter, float_to_int16

        with self._lock:
            if self.recording:
                raise AppError("Kayıt sürerken ses tanıtma yapılamaz.")
            if self.enrolling:
                raise AppError("Ses tanıtma zaten sürüyor.")
            self.enrolling = True
        try:
            if device in ("", None, sources.DEFAULT_DEVICE_LABEL):
                device = None
            src = sources.open_source(device)
            try:
                src.start()
            except Exception as exc:
                raise AppError(f"Mikrofon açılamadı: {exc}") from exc
            rs = _Resampler(src.samplerate)
            out = paths.profiles_dir() / f"tanitma_{int(time.time())}.wav"
            w = WavWriter(out)
            try:
                deadline = time.monotonic() + seconds
                while time.monotonic() < deadline:
                    try:
                        b = src.queue.get(timeout=1.0)
                    except Exception:
                        continue
                    w.write(float_to_int16(rs(b.data)))
                w.write(float_to_int16(rs(np.zeros(0, dtype=np.float32), last=True)))
            finally:
                src.close()
                w.close()
            if w.frames < 16000 * 2:
                raise AppError("Mikrofondan yeterli ses alınamadı.")
            return out
        finally:
            self.enrolling = False
