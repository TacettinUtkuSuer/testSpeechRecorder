"""Analiz işçisi — ana süreçten AYRI bir alt süreç olarak çalışır.

    python -m testloglayici.analysis.worker analyze <test_klasoru>
    python -m testloglayici.analysis.worker enroll <ses.wav> <cikti.npy>

İş bitince süreç kapanır; böylece model belleği işletim sistemine tamamen geri döner
(gc.collect() tek başına bunu garanti edemez). Her parça bitince ara sonuç diske
yazılır: analiz yarıda kesilirse (bilgisayar kapanırsa) kaldığı parçadan devam eder.

İlerleme <test>/_analiz_veri/durum.json dosyasına yazılır; ana süreç oradan okur.
"""

from __future__ import annotations

import argparse
import gc
import hashlib
import logging
import os
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from .. import __version__, config, profiles, store
from ..jsonio import read_json, write_json

log = logging.getLogger("analysis")

W_TRANSCRIBE = 0.85
W_DIARIZE = 0.03
W_EXPORT = 0.02
W_COMPRESS = 0.10


class Progress:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.started = time.time()
        self.state: dict[str, Any] = {
            "stage": "starting", "progress": 0.0, "message": "Başlatılıyor", "eta_seconds": None,
            "started": datetime.now().isoformat(timespec="seconds"), "device": None, "error": None,
            "pid": None,
        }
        self._last = 0.0
        self._eta_base: tuple[float, float] | None = None  # (zaman, ilerleme) ETA ölçümünün başlangıcı

    def update(self, stage: str | None = None, progress: float | None = None, message: str | None = None,
               force: bool = False, **extra: Any) -> None:
        if stage:
            self.state["stage"] = stage
        if message:
            self.state["message"] = message
        if progress is not None:
            progress = max(0.0, min(1.0, progress))
            self.state["progress"] = round(progress, 4)
            if self._eta_base is None and stage in (None, "transcribe"):
                self._eta_base = (time.time(), progress)
            if self._eta_base is not None:
                t0, p0 = self._eta_base
                dp = progress - p0
                dt = time.time() - t0
                if dp > 0.002 and dt > 5:
                    self.state["eta_seconds"] = int(dt / dp * (1.0 - progress))
        self.state.update(extra)
        now = time.monotonic()
        if force or now - self._last > 1.0:
            self._last = now
            write_json(self.path, self.state)


# Ara sonuç biçimi değişince eski ara dosyalar yeniden üretilsin
PIPELINE_VERSION = "2"


def _glossary_hash(text: str, model: str) -> str:
    return hashlib.sha1(f"{PIPELINE_VERSION}|{model}|{text}".encode("utf-8")).hexdigest()[:12]


def analyze(test_dir: Path) -> int:
    from ..recorder.wavfile import read_float32

    test = store.load_test(test_dir)
    if not test:
        raise RuntimeError("test.json bulunamadı")
    cfg = config.load()
    work = test_dir / store.WORK_DIR
    work.mkdir(parents=True, exist_ok=True)
    prog = Progress(work / "durum.json")
    prog.update("starting", 0.0, "Analiz hazırlanıyor", force=True, pid=os.getpid())

    parts = test.get("parts", [])
    if not parts:
        raise RuntimeError("Bu testte ses parçası yok")
    model_name = test.get("model") or cfg.get("model") or "medium"
    language = cfg.get("language") or "tr"
    glossary = config.glossary_prompt(cfg.get("glossary") or [])
    ghash = _glossary_hash(glossary, model_name)
    offsets = store.part_audio_offsets(test)
    total_audio = store.total_audio_seconds(test)

    # ---------------------------------------------------- ses parçalarını hazırla
    existing_audio = store.audio_file(test_dir)
    wavs: list[Path] = []
    decoded_tmp = False
    for i, p in enumerate(parts):
        path = test_dir / p["file"]
        if path.exists():
            wavs.append(path)
            continue
        if existing_audio is None:
            raise RuntimeError(f"Ses parçası bulunamadı: {p['file']}")
        from .compress import decode_part

        dst = work / "yeniden" / Path(p["file"]).name
        if not dst.exists():
            prog.update("prepare", 0.0, f"Ses çözümleniyor ({i + 1}/{len(parts)})", force=True)
            decode_part(existing_audio, offsets[i], int(p["frames"]) / store.SAMPLE_RATE, dst)
        wavs.append(dst)
        decoded_tmp = True

    # ---------------------------------------------------- modeller
    from . import models

    def dl_progress(stage: str, done: float, total: float, msg: str) -> None:
        prog.update("download", None, f"{msg} ({done / max(total, 1) * 100:.0f}%)")

    if not models.speaker_ready():
        models.download_speaker(dl_progress)
    fake_asr = os.environ.get("TESTLOGLAYICI_FAKE_ASR") == "1"  # yalnızca otomatik testler için
    if not fake_asr and not models.whisper_ready(model_name):
        models.download_whisper(model_name, dl_progress)

    # ---------------------------------------------------- 1) metne dökme + ses vektörleri
    import numpy as np

    from . import asr, diarize

    extractor = diarize.EmbeddingExtractor(models.speaker_model_path())
    whisper = None
    device_desc = None
    weights = [max(1, int(p["frames"])) for p in parts]
    wsum = float(sum(weights))
    done_w = 0.0

    for i, (p, wav) in enumerate(zip(parts, wavs)):
        ck_json = work / f"part_{i + 1:03d}.json"
        ck_npy = work / f"part_{i + 1:03d}.npy"
        ck = read_json(ck_json, default=None)
        if ck and ck.get("hash") == ghash and ck_npy.exists():
            done_w += weights[i]
            prog.update("transcribe", W_TRANSCRIBE * done_w / wsum,
                        f"Parça {i + 1}/{len(parts)} daha önce işlenmiş, atlanıyor")
            continue
        if whisper is None:
            prog.update("load", W_TRANSCRIBE * done_w / wsum, "Konuşma tanıma modeli yükleniyor", force=True)
            if fake_asr:
                whisper, device_desc = asr.FakeModel(), "Test (sahte ASR)"
            else:
                whisper, device_desc = asr.load_model(models.whisper_dir(model_name))
            prog.update(device=device_desc, force=True)

        audio = read_float32(wav)
        base = done_w

        def part_progress(frac: float, _i=i, _base=base) -> None:
            prog.update("transcribe", W_TRANSCRIBE * (_base + frac * weights[_i]) / wsum,
                        f"Konuşmalar metne dönüştürülüyor: parça {_i + 1}/{len(parts)}")

        segs = asr.transcribe(whisper, audio, language, glossary, part_progress)
        embs = np.zeros((len(segs), extractor.dim), dtype=np.float32)
        win_meta: list[list[float]] = []  # [satır_no, başlangıç, bitiş]
        win_embs: list[np.ndarray] = []
        for j, s in enumerate(segs):
            win = diarize.segment_window(audio, s["start"], s["end"])
            if win.size >= 1600:
                embs[j] = extractor.embed(win)
            # Uzun satırlarda satır içi konuşmacı değişimini bulmak için kısa pencereler
            for ws, we in diarize.segment_windows(s["start"], s["end"]):
                chunk = audio[int(ws * store.SAMPLE_RATE):int(we * store.SAMPLE_RATE)]
                if chunk.size >= 1600:
                    win_meta.append([j, ws, we])
                    win_embs.append(extractor.embed(chunk))
        np.save(ck_npy, embs)
        np.save(work / f"part_{i + 1:03d}_win.npy",
                np.vstack(win_embs) if win_embs else np.zeros((0, extractor.dim), dtype=np.float32))
        write_json(ck_json, {"hash": ghash, "segments": segs, "windows": win_meta})
        del audio
        gc.collect()
        done_w += weights[i]

    del whisper
    gc.collect()

    # ---------------------------------------------------- 2) konuşmacı ayrıştırma
    prog.update("diarize", W_TRANSCRIBE, "Konuşmacılar ayrıştırılıyor", force=True)
    raw: list[dict[str, Any]] = []  # parça içi zamanlarla satırlar
    emb_list = []
    win_by_seg: dict[int, tuple[list[tuple[float, float]], np.ndarray]] = {}
    for i, p in enumerate(parts):
        ck = read_json(work / f"part_{i + 1:03d}.json", default={"segments": []})
        e = np.load(work / f"part_{i + 1:03d}.npy")
        wf = work / f"part_{i + 1:03d}_win.npy"
        we = np.load(wf) if wf.exists() else np.zeros((0, e.shape[1] if e.ndim == 2 else 256), dtype=np.float32)
        base_idx = len(raw)
        per_seg: dict[int, list[int]] = {}
        for k, (j, _ws, _we) in enumerate(ck.get("windows", [])):
            per_seg.setdefault(int(j), []).append(k)
        for j, s in enumerate(ck["segments"]):
            raw.append({**s, "part": i})
            emb_list.append(e[j])
            if j in per_seg:
                ks = per_seg[j]
                win_by_seg[base_idx + j] = ([(ck["windows"][k][1], ck["windows"][k][2]) for k in ks], we[ks])
    emb = np.vstack(emb_list) if emb_list else np.zeros((0, extractor.dim), dtype=np.float32)
    raw_durations = np.array([s["end"] - s["start"] for s in raw], dtype=np.float32)
    threshold = float(cfg.get("diarization_threshold") or 0.55)
    n_spk = test.get("num_speakers")
    raw_labels, cents = diarize.diarize(emb, raw_durations, threshold, int(n_spk) if n_spk else None)

    # Satır içinde konuşmacı değişiyorsa satırı böl
    final: list[tuple[dict[str, Any], int, np.ndarray]] = []
    n_split = 0
    zero = np.zeros(emb.shape[1] if emb.ndim == 2 and emb.shape[0] else 256, dtype=np.float32)
    for idx, s in enumerate(raw):
        lab = int(raw_labels[idx])
        if idx in win_by_seg and cents.shape[0] > 1:
            wins, wemb = win_by_seg[idx]
            wl = [int(x) for x in np.argmax(diarize.normalize(wemb) @ cents.T, axis=1)]
            pieces = diarize.refine_segment(s, lab, wins, wl)
        else:
            pieces = [(s, lab, False)]
        if len(pieces) > 1:
            n_split += 1
        for piece, plab, was_split in pieces:
            final.append(({**piece, "part": s["part"]}, plab, zero if was_split else emb[idx]))
    if n_split:
        log.info("%d satırda konuşmacı değişimi bulundu ve bölündü", n_split)

    segments: list[dict[str, Any]] = []
    for s, _lab, _e in final:
        i = s["part"]
        p = parts[i]
        st_el = float(p["start_elapsed"]) + s["start"]
        segments.append({
            "part": i + 1,
            "start_elapsed": round(st_el, 2),
            "end_elapsed": round(float(p["start_elapsed"]) + s["end"], 2),
            "audio_offset": round(offsets[i] + s["start"], 2),
            "audio_end": round(offsets[i] + s["end"], 2),
            "clock": store.format_clock(test["start_wall"], st_el),
            "elapsed_str": store.format_elapsed(st_el),
            "text": s["text"],
        })
    labels = np.array([lab for _s, lab, _e in final], dtype=int)
    seg_emb = np.vstack([e for _s, _l, e in final]) if final else np.zeros((0, zero.size), dtype=np.float32)
    durations = np.array([s["audio_end"] - s["audio_offset"] for s in segments], dtype=np.float32)

    # Bölme sonrası hiç satırı kalmayan konuşmacıları çıkar, numaraları ilk konuşma sırasına göre yenile
    order: list[int] = []
    for l in labels:
        if int(l) not in order:
            order.append(int(l))
    remap = {old: new for new, old in enumerate(order)}
    labels = np.array([remap[int(l)] for l in labels], dtype=int)
    cents = cents[order] if len(order) else cents[:0]

    matches = diarize.match_profiles(cents, profiles.embeddings())
    samples = diarize.pick_samples(segments, labels, seg_emb, cents)

    speakers = []
    for k in range(cents.shape[0]):
        sid = f"SPEAKER_{k:02d}"
        name, sim = matches.get(k, (None, None))
        speakers.append({
            "id": sid,
            "name": name,
            "auto_named": name is not None,
            "similarity": round(sim, 3) if sim is not None else None,
            "color": diarize.SPEAKER_COLORS[k % len(diarize.SPEAKER_COLORS)],
            "sample": samples.get(k),
            "total_seconds": round(float(durations[labels == k].sum()), 1) if len(segments) else 0.0,
            "segments": int((labels == k).sum()),
            "centroid": [round(float(x), 5) for x in cents[k]],
        })
    for s, l in zip(segments, labels):
        s["speaker"] = f"SPEAKER_{int(l):02d}"

    # ---------------------------------------------------- 3) çıktı dosyaları
    prog.update("export", W_TRANSCRIBE + W_DIARIZE, "Excel/CSV dosyaları yazılıyor", force=True)
    old = read_json(test_dir / store.ANALYSIS_FILE, default={}) or {}
    analysis: dict[str, Any] = {
        "schema": 1,
        "created": datetime.now().isoformat(timespec="seconds"),
        "app_version": __version__,
        "model": model_name,
        "device": device_desc or old.get("device"),
        "language": language,
        "threshold": threshold,
        "audio_seconds": round(total_audio, 2),
        "speakers": speakers,
        "segments": segments,
        "csv_files": old.get("csv_files", []),
    }
    from ..export import csv_writer

    analysis["csv_files"] = csv_writer.export(test_dir, analysis, test.get("bookmarks"))
    write_json(test_dir / store.ANALYSIS_FILE, analysis, backup=True)

    # ---------------------------------------------------- 4) sıkıştır + ham parçaları temizle
    raw_dir = test_dir / store.RAW_DIR
    raw_present = all((test_dir / p["file"]).exists() for p in parts)
    if raw_present:
        from .compress import compress

        prog.update("compress", W_TRANSCRIBE + W_DIARIZE + W_EXPORT, "Ses sıkıştırılıyor (Opus)", force=True)

        def c_prog(frac: float) -> None:
            prog.update("compress", W_TRANSCRIBE + W_DIARIZE + W_EXPORT + W_COMPRESS * frac,
                        "Ses sıkıştırılıyor (Opus)")

        compress(test_dir, [test_dir / p["file"] for p in parts], total_audio, c_prog)
        shutil.rmtree(raw_dir, ignore_errors=True)
        log.info("Ham parçalar silindi: %s", raw_dir)
    elif decoded_tmp:
        shutil.rmtree(work / "yeniden", ignore_errors=True)

    # Ara dosyaları temizle (durum.json kalır)
    for f in work.glob("part_*.*"):
        try:
            f.unlink()
        except OSError:
            pass
    prog.update("done", 1.0, "Analiz tamamlandı", force=True, eta_seconds=0)
    log.info("Analiz tamamlandı: %s (%d satır, %d konuşmacı)", test_dir.name, len(segments), len(speakers))
    return 0


def enroll(wav: Path, out: Path) -> int:
    import numpy as np

    from ..recorder.wavfile import read_float32
    from . import diarize, models

    if not models.speaker_ready():
        models.download_speaker(lambda *a: None)
    audio = read_float32(wav)
    if audio.size < 16000 * 2:
        raise RuntimeError("Kayıt çok kısa")
    # Sessiz kısımları at (basit enerji eşiği): yalnızca konuşulan kareler
    frame = 400
    n = audio.size // frame
    rms = np.sqrt(np.mean(audio[: n * frame].reshape(n, frame) ** 2, axis=1))
    thr = max(0.005, float(np.percentile(rms, 30)) * 1.5)
    voiced = np.repeat(rms > thr, frame)
    speech = audio[: n * frame][voiced]
    if speech.size < 16000 * 1.5:
        raise RuntimeError("Yeterli konuşma algılanamadı. Mikrofona daha yakın konuşup tekrar deneyin.")
    ex = diarize.EmbeddingExtractor(models.speaker_model_path())
    v = ex.embed(speech)
    np.save(out, v)
    return 0


def main(argv: list[str] | None = None) -> int:
    from .. import logsetup

    logsetup.setup("analysis")
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("analyze")
    a.add_argument("test_dir")
    e = sub.add_parser("enroll")
    e.add_argument("wav")
    e.add_argument("out")
    args = ap.parse_args(argv)

    if args.cmd == "analyze":
        test_dir = Path(args.test_dir)
        try:
            return analyze(test_dir)
        except Exception as exc:
            log.exception("Analiz başarısız: %s", test_dir)
            status_file = test_dir / store.WORK_DIR / "durum.json"
            st = read_json(status_file, default={}) or {}
            st.update(stage="error", error=str(exc) or exc.__class__.__name__,
                      message="Analiz sırasında hata oluştu")
            try:
                write_json(status_file, st)
            except Exception:
                pass
            return 1
    if args.cmd == "enroll":
        try:
            return enroll(Path(args.wav), Path(args.out))
        except Exception as exc:
            log.exception("Ses tanıtma başarısız")
            Path(args.out + ".error").write_text(str(exc), encoding="utf-8")
            return 1
    return 2


if __name__ == "__main__":
    sys.exit(main())
