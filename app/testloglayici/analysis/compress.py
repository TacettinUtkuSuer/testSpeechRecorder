"""Ham WAV parçalarını gömülü FFmpeg (imageio-ffmpeg) ile tek bir Opus .ogg dosyasına çevirir.

24 kbps mono Opus ≈ 11 MB/saat; konuşma için MP3'ten hem daha net hem daha küçük.
libopus yoksa MP3'e düşer. Dönüşüm doğrulanmadan ham parçalar SİLİNMEZ.
"""

from __future__ import annotations

import logging
import re
import subprocess
import sys
from pathlib import Path
from typing import Callable

from .. import store

log = logging.getLogger(__name__)

_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
_BELOW_NORMAL = 0x00004000 if sys.platform == "win32" else 0


def ffmpeg_exe() -> str:
    import imageio_ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()


def _has_encoder(exe: str, name: str) -> bool:
    try:
        out = subprocess.run([exe, "-hide_banner", "-encoders"], capture_output=True, text=True,
                             timeout=30, creationflags=_NO_WINDOW)
        return re.search(rf"\b{name}\b", out.stdout or "") is not None
    except Exception:
        return False


def _parse_time(s: str) -> float | None:
    m = re.search(r"time=(\d+):(\d+):(\d+(?:\.\d+)?)", s)
    if not m:
        return None
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))


def probe_duration(exe: str, path: Path) -> float | None:
    """Dosyayı uçtan uca çözerek gerçek süresini ölçer (bozuk dosyayı yakalar)."""
    try:
        out = subprocess.run([exe, "-hide_banner", "-nostdin", "-i", str(path), "-f", "null", "-"],
                             capture_output=True, text=True, timeout=3600, creationflags=_NO_WINDOW,
                             encoding="utf-8", errors="replace")
        times = [_parse_time(line) for line in (out.stderr or "").splitlines()]
        times = [t for t in times if t is not None]
        return times[-1] if times else None
    except Exception:
        return None


def compress(test_dir: Path, wav_files: list[Path], total_seconds: float,
             progress: Callable[[float], None] | None = None) -> Path:
    exe = ffmpeg_exe()
    use_opus = _has_encoder(exe, "libopus")
    out = test_dir / (store.AUDIO_FILE_BASE + (".ogg" if use_opus else ".mp3"))
    tmp = out.with_name(out.stem + ".tmp" + out.suffix)
    list_file = test_dir / store.WORK_DIR / "concat.txt"
    list_file.parent.mkdir(parents=True, exist_ok=True)
    with open(list_file, "w", encoding="utf-8") as f:
        for w in wav_files:
            p = str(w.resolve()).replace("\\", "/").replace("'", "'\\''")
            f.write(f"file '{p}'\n")

    codec = (["-c:a", "libopus", "-b:a", "24k", "-application", "voip", "-vbr", "on"] if use_opus
             else ["-c:a", "libmp3lame", "-b:a", "32k"])
    cmd = [exe, "-hide_banner", "-nostdin", "-y", "-f", "concat", "-safe", "0", "-i", str(list_file),
           "-ac", "1", "-ar", "16000", *codec, str(tmp)]
    log.info("FFmpeg: %s", " ".join(cmd))
    proc = subprocess.Popen(cmd, stderr=subprocess.PIPE, stdout=subprocess.DEVNULL, text=True,
                            encoding="utf-8", errors="replace", creationflags=_NO_WINDOW | _BELOW_NORMAL)
    tail: list[str] = []
    assert proc.stderr is not None
    buf = ""
    while True:
        ch = proc.stderr.read(256)
        if not ch:
            break
        buf += ch
        parts = re.split(r"[\r\n]", buf)
        buf = parts.pop()
        for line in parts:
            if not line.strip():
                continue
            tail = (tail + [line])[-20:]
            t = _parse_time(line)
            if t is not None and progress and total_seconds > 0:
                progress(min(1.0, t / total_seconds))
    rc = proc.wait()
    if rc != 0 or not tmp.exists():
        raise RuntimeError("Ses sıkıştırma başarısız: " + " | ".join(tail[-5:]))

    dur = probe_duration(exe, tmp)
    if dur is None or abs(dur - total_seconds) > max(2.0, total_seconds * 0.002):
        raise RuntimeError(f"Sıkıştırılmış ses doğrulanamadı (beklenen {total_seconds:.1f} sn, bulunan {dur})")
    tmp.replace(out)
    try:
        list_file.unlink()
    except OSError:
        pass
    if progress:
        progress(1.0)
    return out


def decode_part(audio: Path, start: float, duration: float, dst: Path) -> int:
    """Yeniden analiz için: sıkıştırılmış sesten 16 kHz mono WAV parçası çıkarır. Örnek sayısını döner."""
    import numpy as np

    from ..recorder.wavfile import WavWriter

    exe = ffmpeg_exe()
    dst.parent.mkdir(parents=True, exist_ok=True)
    cmd = [exe, "-hide_banner", "-nostdin", "-ss", f"{start:.3f}", "-t", f"{duration:.3f}",
           "-i", str(audio), "-ac", "1", "-ar", "16000", "-f", "s16le", "-"]
    res = subprocess.run(cmd, capture_output=True, creationflags=_NO_WINDOW)
    if res.returncode != 0:
        raise RuntimeError("Ses çözümlenemedi: " + res.stderr.decode("utf-8", "replace")[-300:])
    pcm = np.frombuffer(res.stdout, dtype="<i2")
    w = WavWriter(dst)
    w.write(pcm)
    w.close()
    return int(pcm.size)
