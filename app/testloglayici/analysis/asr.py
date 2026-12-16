"""Konuşmayı metne dönüştürme: faster-whisper (CTranslate2) + Silero VAD.

* GPU (CUDA) varsa float16, yoksa hata vermeden CPU int8.
* Silero VAD (faster-whisper içinde gömülü ONNX) makine/pompa gürültüsünü atlar;
  yalnızca konuşma olan aralıklar Whisper'a gider.
* Mühendislik terimleri sözlüğü her 30 sn'lik pencereye ipucu (hotwords) ve ilk
  pencereye initial_prompt olarak verilir.
"""

from __future__ import annotations

import gc
import logging
import os
import re
import sys
from pathlib import Path
from typing import Any

import numpy as np

log = logging.getLogger(__name__)

# Whisper'ın gürültü/sessizlikte uydurduğu bilinen Türkçe ifadeler
_HALLUCINATION_PATTERNS = [
    r"altyaz[ıi]",
    r"abone ol",
    r"izledi[ğg]iniz i[çc]in te[şs]ekk",
    r"bir sonraki videoda",
    r"www\.",
    r"\.com\b",
    r"^\W*m\.?k\.?\W*$",
    r"^\W*$",
]
_HALLUCINATION_RE = re.compile("|".join(_HALLUCINATION_PATTERNS), re.IGNORECASE)


def _add_cuda_dll_dirs() -> None:
    """pip ile kurulan nvidia-cublas/cudnn DLL'lerini Windows'ta bulunabilir yap."""
    if sys.platform != "win32":
        return
    import site

    roots = [Path(p) for p in site.getsitepackages()]
    for root in roots:
        nv = root / "nvidia"
        if not nv.is_dir():
            continue
        for bin_dir in nv.glob("*/bin"):
            try:
                os.add_dll_directory(str(bin_dir))
            except OSError:
                pass
            os.environ["PATH"] = str(bin_dir) + os.pathsep + os.environ.get("PATH", "")


def _cpu_threads() -> int:
    # Kayıt devam ediyorsa ona nefes payı bırak
    n = os.cpu_count() or 4
    return max(1, min(8, n - 2))


def load_model(model_dir: Path, prefer_gpu: bool = True):
    """(model, açıklama) döner. GPU denemesi başarısız olursa CPU'ya düşer."""
    _add_cuda_dll_dirs()
    from faster_whisper import WhisperModel

    if prefer_gpu and os.environ.get("TESTLOGLAYICI_FORCE_CPU") != "1":
        try:
            import ctranslate2

            if ctranslate2.get_cuda_device_count() > 0:
                model = WhisperModel(str(model_dir), device="cuda", compute_type="float16")
                # Isınma: cuDNN eksikse hata burada çıkar
                segs, _ = model.transcribe(np.zeros(16000, dtype=np.float32), language="tr", vad_filter=False)
                list(segs)
                log.info("Whisper GPU (CUDA float16) ile yüklendi")
                return model, "GPU (CUDA float16)"
        except Exception as exc:
            log.warning("GPU kullanılamadı, CPU'ya geçiliyor: %s", exc)
            gc.collect()
    model = WhisperModel(str(model_dir), device="cpu", compute_type="int8", cpu_threads=_cpu_threads())
    log.info("Whisper CPU (int8, %d iş parçacığı) ile yüklendi", _cpu_threads())
    return model, f"CPU (int8, {_cpu_threads()} çekirdek)"


def is_hallucination(seg_text: str, avg_logprob: float, no_speech_prob: float, compression_ratio: float) -> bool:
    text = seg_text.strip()
    if not text or _HALLUCINATION_RE.search(text):
        return True
    if no_speech_prob > 0.6 and avg_logprob < -1.0:
        return True
    if compression_ratio > 2.6:
        return True
    return False


class FakeModel:
    """Otomatik testler için: model indirmeden boru hattını uçtan uca çalıştırır."""

    def transcribe(self, audio, **_kw):
        from types import SimpleNamespace

        dur = audio.size / 16000.0
        segs = []
        t, i = 0.5, 1
        while t + 3.0 < dur:
            text = f" Test cümlesi {i}, basınç 5 bar."
            toks = text.split()
            step = 3.0 / len(toks)
            words = [SimpleNamespace(start=t + k * step, end=t + (k + 1) * step - 0.05, word=" " + w,
                                     probability=0.9) for k, w in enumerate(toks)]
            segs.append(SimpleNamespace(start=t, end=t + 3.0, text=text, words=words,
                                        avg_logprob=-0.2, no_speech_prob=0.01, compression_ratio=1.2))
            t += 6.0
            i += 1
        return iter(segs), None


# Kelimeler arasında bu kadar (sn) sessizlik varsa satır bölünür: genellikle söz sırası değişir
PAUSE_SPLIT_SECONDS = 0.8


def split_on_pauses(seg: dict[str, Any], gap: float = PAUSE_SPLIT_SECONDS) -> list[dict[str, Any]]:
    """Whisper, VAD ile birleştirilmiş sesi işlerken iki kişinin konuşmasını tek satıra
    koyabilir. Kelimeler arası uzun duraklamalarda satırı böler."""
    words = seg.get("words") or []
    if len(words) < 2:
        return [seg]
    groups: list[list[dict[str, Any]]] = [[words[0]]]
    for w in words[1:]:
        if w["start"] - groups[-1][-1]["end"] >= gap:
            groups.append([w])
        else:
            groups[-1].append(w)
    if len(groups) == 1:
        return [seg]
    return [words_to_segment(g) for g in groups if "".join(x["word"] for x in g).strip()]


def words_to_segment(words: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "start": words[0]["start"],
        "end": max(words[-1]["end"], words[0]["start"] + 0.2),
        "text": "".join(w["word"] for w in words).strip(),
        "words": words,
    }


def transcribe(model, audio: np.ndarray, language: str, glossary: str, progress=None) -> list[dict[str, Any]]:
    """16 kHz float32 diziyi metne döker. Zamanlar dizinin başına göre saniyedir.

    Her satır kelime zamanlarını da içerir (konuşmacı değişimini satır içinde bulmak için).
    """
    duration = audio.size / 16000.0
    segments, _info = model.transcribe(
        audio,
        language=language or "tr",
        task="transcribe",
        beam_size=5,
        temperature=[0.0, 0.2, 0.4, 0.6],
        condition_on_previous_text=False,  # gürültüde tekrar döngüsünü engeller
        initial_prompt=glossary or None,  # ilk pencere
        hotwords=glossary or None,  # her 30 sn'lik pencere
        no_speech_threshold=0.6,
        log_prob_threshold=-1.0,
        compression_ratio_threshold=2.4,
        word_timestamps=True,
        hallucination_silence_threshold=2.0,  # sessizlikte uydurulan metni atla
        vad_filter=True,
        vad_parameters={
            "threshold": 0.5,
            "min_speech_duration_ms": 250,
            "min_silence_duration_ms": 500,
            "speech_pad_ms": 300,
            "max_speech_duration_s": 25,
        },
    )
    out: list[dict[str, Any]] = []
    for s in segments:
        if progress is not None and duration > 0:
            progress(min(1.0, s.end / duration))
        if is_hallucination(s.text, s.avg_logprob, s.no_speech_prob, s.compression_ratio):
            log.debug("Atlandı (olası uydurma): %r", s.text)
            continue
        words = [
            {"start": round(float(w.start), 3), "end": round(float(w.end), 3), "word": w.word}
            for w in (getattr(s, "words", None) or [])
        ]
        seg = {"start": round(float(s.start), 3), "end": round(float(s.end), 3), "text": s.text.strip(),
               "words": words}
        out.extend(split_on_pauses(seg))
    if progress is not None:
        progress(1.0)
    return out
