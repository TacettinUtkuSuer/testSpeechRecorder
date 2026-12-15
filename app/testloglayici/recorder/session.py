"""Kayıt oturumu: mikrofon -> 16 kHz mono -> 15 dakikalık WAV parçaları.

Tek bir kayıt iş parçacığı vardır:
  * kuyruktan blok alır, 16 kHz'e indirger (soxr), int16 olarak diske yazar,
  * parçayı örnek sayısına göre döndürür (tam 15 dk = 14.400.000 örnek),
  * 5 sn'de bir başlığı günceller + fsync (elektrik kesintisinde en fazla ~5 sn kayıp),
  * mikrofon koparsa (watchdog) PortAudio'yu yeniden başlatıp cihazı tekrar açar ve
    yeni parçaya geçer; kopma süresi zaman ekseninde boşluk olarak işlenir,
  * disk alanını izler; kritik seviyede kaydı düzgünce kapatır.

Bellek kullanımı kayıt süresinden bağımsızdır: hiçbir şey bellekte biriktirilmez.
"""

from __future__ import annotations

import logging
import math
import shutil
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

import numpy as np

from .. import __version__
from .. import store
from . import power, sources
from .wavfile import WavWriter, float_to_int16

log = logging.getLogger(__name__)

SYNC_INTERVAL = 5.0
META_INTERVAL = 60.0
DISK_CHECK_INTERVAL = 30.0
DISK_STOP_BYTES = 500 * 1024 * 1024
DISK_WARN_BYTES = 2 * 1024 * 1024 * 1024
BYTES_PER_HOUR = store.SAMPLE_RATE * 2 * 3600  # ~115 MB/saat
SILENCE_WARN_SECONDS = 15.0
RECONNECT_INTERVAL = 2.0


class _Resampler:
    def __init__(self, in_rate: int, out_rate: int = store.SAMPLE_RATE) -> None:
        self.in_rate = in_rate
        self.out_rate = out_rate
        self._rs = None
        if in_rate != out_rate:
            import soxr

            self._rs = soxr.ResampleStream(in_rate, out_rate, 1, dtype="float32", quality="HQ")

    def __call__(self, x: np.ndarray, last: bool = False) -> np.ndarray:
        if self._rs is None:
            return x
        return self._rs.resample_chunk(x, last=last)


def _db(x: float) -> float:
    return 20.0 * math.log10(max(x, 1e-6))


class RecordingSession:
    def __init__(
        self,
        test_dir: Path,
        test_name: str,
        device_name: str | None,
        model: str,
        num_speakers: int | None = None,
        source_factory: Callable[[str | None], sources.AudioSource] = sources.open_source,
        part_frames: int = store.PART_FRAMES,
    ) -> None:
        self.test_dir = Path(test_dir)
        self.raw_dir = self.test_dir / store.RAW_DIR
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        self.device_name = device_name
        self.source_factory = source_factory
        self.part_frames = part_frames

        self.start_wall = datetime.now()
        self.start_mono = time.monotonic()
        self.test: dict[str, Any] = {
            "schema": 1,
            "name": test_name,
            "start_wall": self.start_wall.isoformat(timespec="milliseconds"),
            "status": store.STATUS_RECORDING,
            "model": model,
            "num_speakers": num_speakers,
            "device": device_name or sources.DEFAULT_DEVICE_LABEL,
            "sample_rate": store.SAMPLE_RATE,
            "parts": [],
            "bookmarks": [],
            "events": [],
            "duration": 0.0,
            "crash_recovered": False,
            "error": None,
            "app_version": __version__,
        }
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._writer: WavWriter | None = None
        self._part_index = 0
        self.stop_reason: str | None = None

        # Arayüz için canlı durum (tek değer; geçmiş tutulmaz)
        self.state = "starting"  # starting | recording | reconnecting | stopping | stopped
        self.level_db = -90.0
        self.peak_db = -90.0
        self.warning: str | None = None
        self.dropped_blocks = 0
        self.disk_free = 0
        self.source_name = ""
        self._silence_since: float | None = None

        store.save_test(self.test_dir, self.test)

    # ------------------------------------------------------------ dış arayüz

    def start(self) -> None:
        """Mikrofonu açar (hata varsa burada fırlatır) ve kayıt iş parçacığını başlatır."""
        self._check_disk(initial=True)
        src = self.source_factory(self.device_name)
        src.start()
        self.source_name = src.name
        self._thread = threading.Thread(target=self._run, args=(src,), name="recorder", daemon=False)
        self._thread.start()

    def stop(self, reason: str | None = None, timeout: float = 30.0) -> None:
        if reason and not self.stop_reason:
            self.stop_reason = reason
        self._stop.set()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=timeout)

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def elapsed(self) -> float:
        return time.monotonic() - self.start_mono

    def add_bookmark(self, note: str = "") -> dict[str, Any]:
        with self._lock:
            el = self.elapsed()
            bm = {
                "elapsed": round(el, 2),
                "clock": store.format_clock(self.test["start_wall"], el),
                "note": (note or "")[:200],
            }
            self.test["bookmarks"].append(bm)
            store.save_test(self.test_dir, self.test)
            log.info("İşaretçi bırakıldı: %s", bm)
            return {**bm, "index": len(self.test["bookmarks"])}

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "test_id": self.test_dir.name,
                "name": self.test["name"],
                "state": self.state,
                "start_wall": self.test["start_wall"],
                "elapsed": round(self.elapsed(), 2),
                "level_db": round(self.level_db, 1),
                "peak_db": round(self.peak_db, 1),
                "parts": len(self.test["parts"]),
                "bookmarks": len(self.test["bookmarks"]),
                "device": self.source_name or self.test["device"],
                "warning": self.warning,
                "dropped_blocks": self.dropped_blocks,
                "disk_free": self.disk_free,
                "disk_hours_left": round(self.disk_free / BYTES_PER_HOUR, 1) if self.disk_free else None,
            }

    # ------------------------------------------------------------ iç işleyiş

    def _event(self, kind: str, message: str) -> None:
        with self._lock:
            self.test["events"].append({"elapsed": round(self.elapsed(), 2), "type": kind, "message": message})
            store.save_test(self.test_dir, self.test)

    def _open_part(self, start_elapsed: float) -> None:
        self._part_index += 1
        rel = f"{store.RAW_DIR}/part_{self._part_index:03d}.wav"
        self._writer = WavWriter(self.test_dir / rel, store.SAMPLE_RATE)
        with self._lock:
            self.test["parts"].append({
                "file": rel,
                "start_elapsed": round(max(0.0, start_elapsed), 3),
                "start_clock": store.format_clock(self.test["start_wall"], start_elapsed),
                "frames": 0,
                "closed": False,
            })
            store.save_test(self.test_dir, self.test)
        log.info("Yeni parça: %s (t=%.2f sn)", rel, start_elapsed)

    def _close_part(self) -> None:
        w, self._writer = self._writer, None
        if w is None:
            return
        try:
            w.close()
        except Exception:
            log.exception("Parça kapatılamadı: %s", w.path)
        with self._lock:
            part = self.test["parts"][-1]
            part["frames"] = w.frames
            part["closed"] = True
            self.test["duration"] = round(store.test_duration(self.test), 3)
            store.save_test(self.test_dir, self.test)
        if w.frames == 0:
            # Boş parça (ör. açılır açılmaz kopma): dosyayı ve kaydı kaldır
            try:
                w.path.unlink()
            except OSError:
                pass
            with self._lock:
                self.test["parts"].pop()
                self._part_index -= 1
                store.save_test(self.test_dir, self.test)

    def _sync_meta(self) -> None:
        if self._writer is None:
            return
        with self._lock:
            self.test["parts"][-1]["frames"] = self._writer.frames
            self.test["duration"] = round(store.test_duration(self.test), 3)
            store.save_test(self.test_dir, self.test)

    def _check_disk(self, initial: bool = False) -> None:
        try:
            self.disk_free = shutil.disk_usage(self.test_dir).free
        except OSError:
            return
        if self.disk_free < DISK_STOP_BYTES:
            msg = "Diskte yer kalmadı (500 MB altı). Kayıt güvenli şekilde durduruldu."
            if initial:
                raise RuntimeError("Diskte yeterli boş alan yok (en az 500 MB gerekli).")
            self.warning = msg
            log.error(msg)
            self.stop_reason = msg
            self._stop.set()
        elif self.disk_free < DISK_WARN_BYTES:
            self.warning = f"Disk alanı azalıyor: ~{self.disk_free / BYTES_PER_HOUR:.1f} saatlik yer kaldı."

    def _update_level(self, x: np.ndarray, now: float) -> None:
        if x.size == 0:
            return
        peak = float(np.max(np.abs(x)))
        rms = float(np.sqrt(np.mean(np.square(x, dtype=np.float32))))
        self.level_db = _db(rms)
        self.peak_db = _db(peak)
        if peak < 1e-5:  # dijital sessizlik: mikrofon kapalı/sessize alınmış olabilir
            if self._silence_since is None:
                self._silence_since = now
            elif now - self._silence_since > SILENCE_WARN_SECONDS:
                self.warning = "Mikrofondan ses gelmiyor (sessize alınmış veya kapalı olabilir)."
        else:
            if self._silence_since is not None and self.warning and "ses gelmiyor" in self.warning:
                self.warning = None
            self._silence_since = None

    def _run(self, src: sources.AudioSource) -> None:
        power.prevent_sleep()
        try:
            self._record_loop(src)
        except Exception as exc:
            log.exception("Kayıt döngüsünde hata")
            self.stop_reason = self.stop_reason or f"Kayıt hatası: {exc}"
            with self._lock:
                self.test["error"] = str(exc)
        finally:
            try:
                src.close()
            except Exception:
                pass
            self._close_part()
            with self._lock:
                self.test["status"] = store.STATUS_RECORDED if self.test["parts"] else store.STATUS_ERROR
                if not self.test["parts"] and not self.test.get("error"):
                    self.test["error"] = "Kayıtta hiç ses verisi yok."
                self.test["duration"] = round(max(store.test_duration(self.test), self.elapsed()), 3)
                self.test["stopped_wall"] = datetime.now().isoformat(timespec="milliseconds")
                if self.stop_reason:
                    self.test["stop_reason"] = self.stop_reason
                store.save_test(self.test_dir, self.test)
            self.state = "stopped"
            power.allow_sleep()
            log.info("Kayıt bitti: %s (%.1f sn)", self.test_dir.name, self.test["duration"])

    def _record_loop(self, src: sources.AudioSource) -> None:
        import queue as _q

        resample = _Resampler(src.samplerate)
        last_sync = last_meta = last_disk = time.monotonic()
        part_needs_open = True
        source_closed = False
        self.state = "recording"

        while True:
            stopping = self._stop.is_set()
            if stopping and not source_closed:
                # Yeni veri gelmesini durdur, kuyrukta kalanları yazıp çık
                self.state = "stopping"
                try:
                    src.close()
                except Exception:
                    pass
                source_closed = True
            try:
                block = src.queue.get(timeout=0.5)
            except _q.Empty:
                block = None
                if stopping:
                    tail = resample(np.zeros(0, dtype=np.float32), last=True)
                    if tail.size and self._writer is not None:
                        self._write_samples(tail)
                    break

            now = time.monotonic()
            if block is not None:
                if part_needs_open:
                    # Bloğun ilk örneğinin gerçek zamanı (callback anı - blok süresi)
                    first_t = block.t_mono - block.data.size / src.samplerate
                    self._open_part(first_t - self.start_mono)
                    part_needs_open = False
                y = resample(block.data)
                self._update_level(block.data, now)
                self._write_samples(y, block.t_mono)
                self.dropped_blocks = src.dropped_blocks

            if now - last_sync >= SYNC_INTERVAL and self._writer is not None:
                self._writer.sync()
                last_sync = now
            if now - last_meta >= META_INTERVAL:
                self._sync_meta()
                last_meta = now
            if now - last_disk >= DISK_CHECK_INTERVAL:
                self._check_disk()
                last_disk = now

            if not stopping and block is None and not src.healthy():
                # ------------------------------------------- watchdog: yeniden bağlan
                log.warning("Mikrofon yanıt vermiyor: %s", src.error or "veri gelmiyor")
                self._close_part()
                part_needs_open = True
                try:
                    src.close()
                except Exception:
                    pass
                self.state = "reconnecting"
                self.warning = (
                    "Mikrofon bağlantısı koptu, yeniden bağlanılıyor... "
                    "(Sık oluyorsa: Güç Seçenekleri > USB seçici askıya alma > Devre dışı)"
                )
                self._event("mic_disconnected", "Mikrofon bağlantısı koptu")
                src = self._reconnect()
                if src is None:
                    break  # durdurma istendi
                resample = _Resampler(src.samplerate)
                self.source_name = src.name
                self.state = "recording"
                self.warning = None
                self._event("mic_reconnected", f"Mikrofon yeniden bağlandı: {src.name}")

    def _reconnect(self) -> sources.AudioSource | None:
        attempt = 0
        while not self._stop.is_set():
            attempt += 1
            sources.reinit_portaudio()
            src = None
            try:
                src = self.source_factory(self.device_name)
                src.start()
                # Gerçekten veri geliyor mu?
                deadline = time.monotonic() + 3.0
                while time.monotonic() < deadline and src.queue.empty() and not self._stop.is_set():
                    time.sleep(0.05)
                if not src.queue.empty():
                    log.info("Mikrofon yeniden bağlandı (%d. deneme)", attempt)
                    return src
                raise RuntimeError("veri gelmiyor")
            except Exception as exc:
                if src is not None:
                    try:
                        src.close()
                    except Exception:
                        pass
                if attempt == 1 or attempt % 15 == 0:
                    log.warning("Yeniden bağlanma denemesi %d başarısız: %s", attempt, exc)
            self._stop.wait(RECONNECT_INTERVAL)
        return None

    def _write_samples(self, y: np.ndarray, t_block_end: float | None = None) -> None:
        """Parça sınırını tam örnek sayısında keserek yazar."""
        pos = 0
        while pos < y.size:
            if self._writer is None:
                return
            room = self.part_frames - self._writer.frames
            chunk = y[pos : pos + room]
            self._writer.write(float_to_int16(chunk))
            pos += chunk.size
            if self._writer.frames >= self.part_frames and pos <= y.size:
                with self._lock:
                    prev = self.test["parts"][-1]
                    by_samples = prev["start_elapsed"] + self._writer.frames / store.SAMPLE_RATE
                self._close_part()
                # Ses kartı saati ile sistem saati arasındaki kaymayı (drift) her parçada
                # düzelt; ölçüm anlamsızsa (ör. hızlandırılmış test) örnek sayısına güven.
                start = by_samples
                if t_block_end is not None:
                    remaining = (y.size - pos) / store.SAMPLE_RATE
                    by_clock = (t_block_end - remaining) - self.start_mono
                    if abs(by_clock - by_samples) < 2.0:
                        start = by_clock
                self._open_part(start)
