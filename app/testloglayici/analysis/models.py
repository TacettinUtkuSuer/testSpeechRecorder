"""Yapay zeka modellerinin indirilmesi ve yerel yolları.

Bu modülün üst seviyesi hafiftir (ana süreç model durumunu sorgulayabilsin diye);
ağır kütüphaneler yalnızca indirme fonksiyonlarının içinde import edilir.

Komut satırı (kurulum ekranı ve Ayarlar > Model indir tarafından alt süreçte çalıştırılır):
    python -m testloglayici.analysis.models --whisper medium --speaker --progress-file p.json
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import threading
import time
from pathlib import Path
from typing import Callable

from .. import paths
from ..jsonio import write_json

log = logging.getLogger(__name__)

WHISPER_REPOS = {
    "small": "Systran/faster-whisper-small",
    "medium": "Systran/faster-whisper-medium",
    "large-v3-turbo": "mobiuslabsgmbh/faster-whisper-large-v3-turbo",
}
WHISPER_APPROX_MB = {"small": 480, "medium": 1500, "large-v3-turbo": 1600}
WHISPER_FILES = ["config.json", "preprocessor_config.json", "model.bin", "tokenizer.json", "vocabulary.*"]

SPEAKER_MODEL_FILE = "wespeaker_en_voxceleb_resnet34_LM.onnx"
SPEAKER_MODEL_URL = (
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/"
    "speaker-recongition-models/" + SPEAKER_MODEL_FILE
)
SPEAKER_MODEL_MIN_BYTES = 20 * 1024 * 1024

COMPLETE_MARKER = ".tamamlandi"

Progress = Callable[[str, float, float, str], None]  # (aşama, yapılan, toplam, mesaj)


def whisper_dir(name: str) -> Path:
    return paths.models_dir() / "whisper" / name


def whisper_ready(name: str) -> bool:
    return (whisper_dir(name) / COMPLETE_MARKER).exists() and (whisper_dir(name) / "model.bin").exists()


def speaker_model_path() -> Path:
    return paths.models_dir() / "speaker" / SPEAKER_MODEL_FILE


def speaker_ready() -> bool:
    p = speaker_model_path()
    return p.exists() and p.stat().st_size >= SPEAKER_MODEL_MIN_BYTES


def status() -> dict:
    return {
        "whisper": {name: whisper_ready(name) for name in WHISPER_REPOS},
        "speaker": speaker_ready(),
    }


def _enable_system_certificates() -> None:
    """Kurumsal ağlardaki SSL denetimi için Windows sertifika deposunu kullan."""
    try:
        import truststore

        truststore.inject_into_ssl()
    except Exception:
        pass


def _dir_size(p: Path) -> int:
    total = 0
    for root, _dirs, files in os.walk(p):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total


def download_whisper(name: str, progress: Progress) -> Path:
    if name not in WHISPER_REPOS:
        raise ValueError(f"Bilinmeyen model: {name}")
    target = whisper_dir(name)
    if whisper_ready(name):
        progress("whisper", 1, 1, f"{name} modeli zaten hazır")
        return target
    _enable_system_certificates()
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
    from huggingface_hub import HfApi, snapshot_download

    repo = WHISPER_REPOS[name]
    total = WHISPER_APPROX_MB[name] * 1024 * 1024
    try:
        info = HfApi().model_info(repo, files_metadata=True)
        import fnmatch

        sizes = [
            s.size or 0 for s in (info.siblings or [])
            if any(fnmatch.fnmatch(s.rfilename, pat) for pat in WHISPER_FILES)
        ]
        if sum(sizes) > 0:
            total = sum(sizes)
    except Exception as exc:
        log.warning("Model boyutu alınamadı (%s), tahmini değer kullanılacak", exc)

    target.mkdir(parents=True, exist_ok=True)
    done = threading.Event()
    err: list[BaseException] = []

    def worker():
        try:
            for attempt in range(1, 4):
                try:
                    snapshot_download(repo, local_dir=str(target), allow_patterns=WHISPER_FILES)
                    return
                except Exception as exc:  # ağ kesintisinde yeniden dene (kaldığı yerden devam)
                    if attempt == 3:
                        raise
                    log.warning("İndirme hatası (%d/3): %s", attempt, exc)
                    time.sleep(3 * attempt)
        except BaseException as exc:
            err.append(exc)
        finally:
            done.set()

    threading.Thread(target=worker, daemon=True).start()
    while not done.wait(0.5):
        cur = _dir_size(target)
        progress("whisper", min(cur, total), total, f"Konuşma tanıma modeli ({name}) indiriliyor")
    if err:
        raise err[0]
    if not (target / "model.bin").exists():
        raise RuntimeError("Model dosyası indirilemedi (model.bin yok)")
    (target / COMPLETE_MARKER).write_text(repo, encoding="utf-8")
    progress("whisper", total, total, f"{name} modeli hazır")
    return target


def download_speaker(progress: Progress) -> Path:
    target = speaker_model_path()
    if speaker_ready():
        progress("speaker", 1, 1, "Konuşmacı modeli zaten hazır")
        return target
    _enable_system_certificates()
    import urllib.request

    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".part")
    last_exc: Exception | None = None
    for attempt in range(1, 4):
        try:
            req = urllib.request.Request(SPEAKER_MODEL_URL, headers={"User-Agent": "TestLoglayici"})
            with urllib.request.urlopen(req, timeout=60) as resp, open(tmp, "wb") as out:
                total = int(resp.headers.get("Content-Length") or 27 * 1024 * 1024)
                got = 0
                while True:
                    chunk = resp.read(1024 * 256)
                    if not chunk:
                        break
                    out.write(chunk)
                    got += len(chunk)
                    progress("speaker", got, total, "Konuşmacı ayrıştırma modeli indiriliyor")
            if tmp.stat().st_size < SPEAKER_MODEL_MIN_BYTES:
                raise RuntimeError("İndirilen dosya eksik")
            os.replace(tmp, target)
            progress("speaker", 1, 1, "Konuşmacı modeli hazır")
            return target
        except Exception as exc:
            last_exc = exc
            log.warning("Konuşmacı modeli indirme hatası (%d/3): %s", attempt, exc)
            time.sleep(2 * attempt)
    raise RuntimeError(f"Konuşmacı modeli indirilemedi: {last_exc}")


def main(argv: list[str] | None = None) -> int:
    from .. import logsetup

    logsetup.setup("models")
    ap = argparse.ArgumentParser()
    ap.add_argument("--whisper", action="append", default=[])
    ap.add_argument("--speaker", action="store_true")
    ap.add_argument("--progress-file")
    args = ap.parse_args(argv)
    pf = Path(args.progress_file) if args.progress_file else None
    last_write = [0.0]

    def progress(stage: str, done: float, total: float, msg: str) -> None:
        now = time.monotonic()
        if pf is None or (now - last_write[0] < 0.4 and done < total):
            return
        last_write[0] = now
        write_json(pf, {"stage": stage, "done": done, "total": total, "message": msg, "error": None})

    try:
        if args.speaker:
            download_speaker(progress)
        for name in args.whisper:
            download_whisper(name, progress)
        if pf:
            write_json(pf, {"stage": "done", "done": 1, "total": 1, "message": "Tamamlandı", "error": None})
        return 0
    except Exception as exc:
        log.exception("Model indirme başarısız")
        if pf:
            write_json(pf, {"stage": "error", "done": 0, "total": 1, "message": str(exc), "error": str(exc)})
        return 1


if __name__ == "__main__":
    sys.exit(main())
