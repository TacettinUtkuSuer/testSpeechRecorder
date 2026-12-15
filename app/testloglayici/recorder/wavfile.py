"""Çökmeye dayanıklı 16 kHz / mono / 16-bit PCM WAV yazıcı ve okuyucu.

Standart WAV yazıcılar RIFF başlığındaki boyut alanlarını yalnızca dosya kapanırken
yazar; elektrik kesilirse başlık "0 bayt" kalır. Bu yazıcı başlığı birkaç saniyede bir
güncelleyip fsync yapar; kesinti olsa bile en fazla birkaç saniyelik ses kaybolur.
Kalan bozukluk da `repair()` ile dosya boyutundan onarılır.
"""

from __future__ import annotations

import os
import struct
from pathlib import Path

import numpy as np

HEADER_SIZE = 44


def _header(data_bytes: int, sample_rate: int, channels: int = 1, bits: int = 16) -> bytes:
    block_align = channels * bits // 8
    byte_rate = sample_rate * block_align
    return (
        b"RIFF"
        + struct.pack("<I", 36 + data_bytes)
        + b"WAVE"
        + b"fmt "
        + struct.pack("<IHHIIHH", 16, 1, channels, sample_rate, byte_rate, block_align, bits)
        + b"data"
        + struct.pack("<I", data_bytes)
    )


class WavWriter:
    def __init__(self, path: Path, sample_rate: int = 16000) -> None:
        self.path = Path(path)
        self.sample_rate = sample_rate
        self.frames = 0
        self._f = open(self.path, "wb", buffering=0)
        self._f.write(_header(0, sample_rate))

    def write(self, samples_int16: np.ndarray) -> None:
        if samples_int16.size == 0:
            return
        data = np.ascontiguousarray(samples_int16, dtype="<i2").tobytes()
        self._f.write(data)
        self.frames += samples_int16.size

    def sync(self) -> None:
        """Başlığı güncelle ve veriyi diske kalıcı yaz."""
        f = self._f
        data_bytes = self.frames * 2
        f.seek(4)
        f.write(struct.pack("<I", 36 + data_bytes))
        f.seek(40)
        f.write(struct.pack("<I", data_bytes))
        f.seek(0, os.SEEK_END)
        try:
            os.fsync(f.fileno())
        except OSError:
            pass

    def close(self) -> None:
        if self._f.closed:
            return
        try:
            self.sync()
        finally:
            self._f.close()


def float_to_int16(x: np.ndarray) -> np.ndarray:
    return (np.clip(x, -1.0, 1.0) * 32767.0).astype(np.int16)


def frames_in_file(path: Path) -> int:
    size = Path(path).stat().st_size
    return max(0, (size - HEADER_SIZE) // 2)


def repair(path: Path, sample_rate: int = 16000) -> int:
    """Yarım kalmış WAV dosyasının başlığını dosya boyutundan yeniden yazar.

    Dönen değer: dosyadaki örnek (frame) sayısı. Dosya kullanılamazsa 0.
    """
    path = Path(path)
    try:
        size = path.stat().st_size
    except OSError:
        return 0
    if size < HEADER_SIZE:
        return 0
    with open(path, "r+b") as f:
        head = f.read(12)
        if head[:4] != b"RIFF" or head[8:12] != b"WAVE":
            return 0
        frames = (size - HEADER_SIZE) // 2
        data_bytes = frames * 2
        if HEADER_SIZE + data_bytes != size:
            f.truncate(HEADER_SIZE + data_bytes)
        f.seek(0)
        f.write(_header(data_bytes, sample_rate))
        f.flush()
        os.fsync(f.fileno())
    return frames


def read_float32(path: Path, start: int = 0, count: int | None = None) -> np.ndarray:
    """Kendi yazdığımız 16-bit mono WAV'ı float32 olarak okur (kısmi okuma destekli)."""
    total = frames_in_file(path)
    start = max(0, min(start, total))
    if count is None or start + count > total:
        count = total - start
    if count <= 0:
        return np.zeros(0, dtype=np.float32)
    with open(path, "rb") as f:
        f.seek(HEADER_SIZE + start * 2)
        raw = f.read(count * 2)
    return np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
