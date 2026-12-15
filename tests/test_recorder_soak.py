"""Kayıt motoru dayanıklılık testi.

Varsayılan: 1 saatlik kayıt hızlandırılmış olarak simüle edilir.
Tam test:   SOAK_HOURS=10 python -m pytest tests/test_recorder_soak.py -s
"""

import os
import threading
import time

import numpy as np
import pytest

psutil = pytest.importorskip("psutil")
pytest.importorskip("soxr")

from testloglayici import store  # noqa: E402
from testloglayici.recorder import sources, wavfile  # noqa: E402
from testloglayici.recorder.session import RecordingSession  # noqa: E402

HOURS = float(os.environ.get("SOAK_HOURS", "1"))


def _run_until(session, src_holder, seconds_audio, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        produced = sum(s.produced_frames / s.samplerate for s in src_holder)
        if produced >= seconds_audio:
            return
        time.sleep(0.2)
    raise AssertionError("Simülasyon zaman aşımına uğradı")


def test_long_recording_memory_flat(tmp_path):
    srcs = []

    def factory(_name):
        s = sources.FakeSource(samplerate=48000, speed=5000)
        srcs.append(s)
        return s

    d = store.create_test_dir(tmp_path, "Soak")
    sess = RecordingSession(d, "Soak", None, "small", source_factory=factory)
    proc = psutil.Process()
    samples = []
    stop = threading.Event()

    def sampler():
        while not stop.wait(0.5):
            samples.append(proc.memory_info().rss)

    t = threading.Thread(target=sampler, daemon=True)
    t.start()
    sess.start()
    _run_until(sess, srcs, HOURS * 3600, timeout=600 * max(1, HOURS))
    sess.stop()
    stop.set()
    t.join()

    test = store.load_test(d)
    assert test["status"] == "recorded"
    parts = test["parts"]
    assert len(parts) == int(np.ceil(HOURS * 3600 / store.PART_SECONDS - 1e-9)) or len(parts) >= HOURS * 4
    for p in parts[:-1]:
        assert p["frames"] == store.PART_FRAMES  # tam 15 dk
    for p in parts:
        assert wavfile.frames_in_file(d / p["file"]) == p["frames"]
    produced = sum(s.produced_frames for s in srcs) / 48000 * 16000
    assert abs(sum(p["frames"] for p in parts) - produced) < 16000  # örnek kaybı yok
    assert sess.dropped_blocks == 0

    # Bellek: ilk %20'den sonra büyüme olmamalı
    warm = samples[len(samples) // 5:]
    growth_mb = (max(warm) - warm[0]) / 1e6
    print(f"\n{HOURS} saat simüle edildi, {len(parts)} parça, RSS {warm[0]/1e6:.0f}->{max(warm)/1e6:.0f} MB")
    assert growth_mb < 25


def test_microphone_disconnect_reconnect(tmp_path, monkeypatch):
    monkeypatch.setattr("testloglayici.recorder.session.RECONNECT_INTERVAL", 0.1)
    calls = []

    def factory(_name):
        calls.append(1)
        fail = 2.0 if len(calls) == 1 else None  # ilk bağlantı 2 sn sonra kopar
        if len(calls) == 2:
            raise RuntimeError("cihaz yok")  # ilk yeniden bağlanma denemesi başarısız
        return sources.FakeSource(samplerate=44100, speed=1.0, fail_after=fail)

    d = store.create_test_dir(tmp_path, "Kopma")
    sess = RecordingSession(d, "Kopma", "USB Mic", "small", source_factory=factory)
    sess.start()
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline and len(store.load_test(d)["parts"]) < 2:
        time.sleep(0.2)
    time.sleep(1.0)
    sess.stop()
    t = store.load_test(d)
    kinds = [e["type"] for e in t["events"]]
    assert "mic_disconnected" in kinds and "mic_reconnected" in kinds
    assert len(t["parts"]) == 2
    gap = t["parts"][1]["start_elapsed"] - (t["parts"][0]["start_elapsed"] + t["parts"][0]["frames"] / 16000)
    assert gap > 0.3  # kopma süresi zaman ekseninde boşluk olarak duruyor
    assert t["status"] == "recorded"


def test_bookmarks(tmp_path):
    d = store.create_test_dir(tmp_path, "BM")
    sess = RecordingSession(d, "BM", None, "small", source_factory=lambda n: sources.FakeSource(speed=1))
    sess.start()
    time.sleep(0.5)
    a = sess.add_bookmark()
    b = sess.add_bookmark("vana açıldı")
    sess.stop()
    t = store.load_test(d)
    assert a["index"] == 1 and b["index"] == 2
    assert t["bookmarks"][1]["note"] == "vana açıldı"
