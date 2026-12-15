"""Ses kaynakları: gerçek mikrofon (sounddevice/PortAudio) ve test için sahte kaynak.

Ses geri çağırma (callback) fonksiyonu SADECE veriyi kopyalayıp sınırlı bir kuyruğa
koyar; disk işlemi veya hesaplama yapmaz. Böylece disk anlık yavaşlasa bile ses
akışı kesilmez ve bellek büyümez (kuyruk dolarsa en eski blok değil yeni blok düşer
ve sayılır).
"""

from __future__ import annotations

import logging
import os
import queue
import threading
import time
from dataclasses import dataclass
from typing import Any

import numpy as np

log = logging.getLogger(__name__)

BLOCK_SECONDS = 0.1
QUEUE_BLOCKS = 300  # 30 sn tampon (~ 30 sn * 48000 * 4 bayt = 5.7 MB üst sınır)
DEFAULT_DEVICE_LABEL = "Varsayılan mikrofon"


@dataclass
class Block:
    t_mono: float  # bloğun SON örneğinin geldiği andaki time.monotonic()
    data: np.ndarray  # float32 mono, kaynağın örnekleme hızında


def fake_audio_enabled() -> bool:
    return os.environ.get("TESTLOGLAYICI_FAKE_AUDIO") == "1"


# ---------------------------------------------------------------- cihaz listesi

def _sd():
    import sounddevice as sd

    return sd


def reinit_portaudio() -> None:
    """PortAudio cihaz listesini yeniler (USB mikrofon yeniden takıldığında gerekli)."""
    if fake_audio_enabled():
        return
    sd = _sd()
    try:
        sd._terminate()
    except Exception:
        pass
    try:
        sd._initialize()
    except Exception:
        log.exception("PortAudio yeniden başlatılamadı")


def _preferred_hostapi_index(sd) -> int | None:
    """Windows'ta WASAPI (kısaltılmamış adlar, düşük gecikme); yoksa varsayılan."""
    try:
        apis = sd.query_hostapis()
    except Exception:
        return None
    for i, api in enumerate(apis):
        if "WASAPI" in api.get("name", ""):
            return i
    return None


def list_devices() -> list[dict[str, Any]]:
    if fake_audio_enabled():
        return [{"name": "Sahte Test Mikrofonu", "samplerate": 48000, "is_default": True, "hostapi": "fake"}]
    sd = _sd()
    try:
        devices = sd.query_devices()
        apis = sd.query_hostapis()
    except Exception:
        log.exception("Cihazlar listelenemedi")
        return []
    pref = _preferred_hostapi_index(sd)
    if pref is None:
        try:
            pref = sd.default.hostapi
        except Exception:
            pref = 0
    default_in = apis[pref].get("default_input_device", -1) if 0 <= pref < len(apis) else -1
    out, seen = [], set()
    for idx, d in enumerate(devices):
        if d.get("max_input_channels", 0) <= 0 or d.get("hostapi") != pref:
            continue
        name = d["name"]
        if name in seen:
            continue
        seen.add(name)
        out.append({
            "name": name,
            "samplerate": int(d.get("default_samplerate") or 48000),
            "is_default": idx == default_in,
            "hostapi": apis[pref]["name"] if 0 <= pref < len(apis) else "",
        })
    out.sort(key=lambda x: (not x["is_default"], x["name"].lower()))
    return out


def _find_device(sd, wanted: str | None) -> tuple[int, dict] | None:
    devices = sd.query_devices()
    apis = sd.query_hostapis()
    pref = _preferred_hostapi_index(sd)
    if pref is None:
        pref = sd.default.hostapi
    candidates = [
        (i, d) for i, d in enumerate(devices)
        if d.get("max_input_channels", 0) > 0 and d.get("hostapi") == pref
    ]
    if wanted:
        for i, d in candidates:
            if d["name"] == wanted:
                return i, d
        low = wanted.lower()
        for i, d in candidates:  # MME adları 31 karakterde kesilir; kısmi eşleşme
            if d["name"].lower().startswith(low[:28]) or low.startswith(d["name"].lower()[:28]):
                return i, d
        return None
    default_in = apis[pref].get("default_input_device", -1)
    for i, d in candidates:
        if i == default_in:
            return i, d
    return candidates[0] if candidates else None


# ---------------------------------------------------------------- kaynaklar

class AudioSource:
    samplerate: int = 16000
    name: str = ""

    def __init__(self) -> None:
        self.queue: "queue.Queue[Block]" = queue.Queue(maxsize=QUEUE_BLOCKS)
        self.dropped_blocks = 0
        self.last_data_mono = time.monotonic()
        self.error: str | None = None

    def _push(self, data: np.ndarray, t: float) -> None:
        self.last_data_mono = t
        try:
            self.queue.put_nowait(Block(t, data))
        except queue.Full:
            self.dropped_blocks += 1

    def start(self) -> None:
        raise NotImplementedError

    def close(self) -> None:
        raise NotImplementedError

    def healthy(self, timeout: float = 3.0) -> bool:
        return self.error is None and (time.monotonic() - self.last_data_mono) < timeout


class MicrophoneSource(AudioSource):
    def __init__(self, device_name: str | None) -> None:
        super().__init__()
        self.wanted = device_name
        self._stream = None

    def start(self) -> None:
        sd = _sd()
        found = _find_device(sd, self.wanted)
        if found is None:
            raise RuntimeError(f"Mikrofon bulunamadı: {self.wanted or DEFAULT_DEVICE_LABEL}")
        index, info = found
        self.name = info["name"]
        self.samplerate = int(info.get("default_samplerate") or 48000)
        blocksize = int(self.samplerate * BLOCK_SECONDS)
        max_ch = max(1, int(info.get("max_input_channels", 1)))

        def callback(indata, frames, time_info, status):  # PortAudio iş parçacığı
            if status and status.input_overflow:
                self.dropped_blocks += 1
            if indata.shape[1] == 1:
                mono = indata[:, 0].copy()
            else:
                mono = indata.mean(axis=1, dtype=np.float32)
            self._push(mono, time.monotonic())

        def finished():
            if self.error is None:
                self.error = "Ses akışı beklenmedik şekilde durdu"

        attempts: list[dict[str, Any]] = []
        is_wasapi = "WASAPI" in sd.query_hostapis(info["hostapi"])["name"]
        if is_wasapi:
            attempts.append({"channels": 1, "extra_settings": sd.WasapiSettings(auto_convert=True)})
        attempts.append({"channels": 1})
        if max_ch > 1:
            attempts.append({"channels": min(2, max_ch)})
        last_exc: Exception | None = None
        for kw in attempts:
            try:
                stream = sd.InputStream(
                    device=index,
                    samplerate=self.samplerate,
                    blocksize=blocksize,
                    dtype="float32",
                    latency="high",
                    callback=callback,
                    finished_callback=finished,
                    **kw,
                )
                stream.start()
                self._stream = stream
                self.last_data_mono = time.monotonic()
                log.info("Mikrofon açıldı: %s @ %d Hz (%s)", self.name, self.samplerate, kw.get("channels"))
                return
            except Exception as exc:  # bir sonraki ayarı dene
                last_exc = exc
                log.warning("Mikrofon bu ayarla açılamadı %s: %s", kw.get("channels"), exc)
        raise RuntimeError(f"Mikrofon açılamadı: {last_exc}")

    def healthy(self, timeout: float = 3.0) -> bool:
        if self._stream is not None:
            try:
                if not self._stream.active:
                    return False
            except Exception:
                return False
        return super().healthy(timeout)

    def close(self) -> None:
        s, self._stream = self._stream, None
        if s is None:
            return
        try:
            s.abort(ignore_errors=True)
        except Exception:
            pass
        try:
            s.close(ignore_errors=True)
        except Exception:
            pass


class FakeSource(AudioSource):
    """Testler ve mikrofonsuz geliştirme için: konuşma benzeri ton + gürültü üretir.

    speed > 1 ise gerçek zamandan hızlı üretir (10 saatlik dayanıklılık testi için).
    """

    def __init__(self, samplerate: int = 48000, speed: float = 1.0, fail_after: float | None = None) -> None:
        super().__init__()
        self.name = "Sahte Test Mikrofonu"
        self.samplerate = samplerate
        self.speed = speed
        self.fail_after = fail_after
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.produced_frames = 0

    def start(self) -> None:
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="fake-audio", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        n = int(self.samplerate * BLOCK_SECONDS)
        rng = np.random.default_rng(1)
        t0 = time.monotonic()
        k = 0
        while not self._stop.is_set():
            if self.fail_after is not None and k * BLOCK_SECONDS >= self.fail_after:
                self.error = "Sahte kopma"
                return
            t = (np.arange(n) + k * n) / self.samplerate
            env = 0.5 * (1 + np.sin(2 * np.pi * 0.2 * t))
            data = (0.2 * env * np.sin(2 * np.pi * 220 * t) + 0.01 * rng.standard_normal(n)).astype(np.float32)
            k += 1
            target = t0 + k * BLOCK_SECONDS / self.speed
            if self.speed <= 1.0:
                delay = target - time.monotonic()
                if delay > 0:
                    self._stop.wait(delay)
            # Hızlı modda kuyruğu taşırmamak için bekle (gerçek mikrofonda bu olmaz)
            while self.speed > 1.0 and self.queue.qsize() > QUEUE_BLOCKS // 2 and not self._stop.is_set():
                time.sleep(0.001)
            self.produced_frames += n
            self._push(data, time.monotonic())

    def close(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)


def open_source(device_name: str | None) -> AudioSource:
    if fake_audio_enabled():
        speed = float(os.environ.get("TESTLOGLAYICI_FAKE_SPEED", "1"))
        return FakeSource(speed=speed)
    return MicrophoneSource(device_name)
