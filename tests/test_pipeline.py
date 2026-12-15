"""Uçtan uca analiz boru hattı: kayıt -> VAD/ASR (sahte) -> ses vektörleri -> kümeleme ->
CSV -> Opus sıkıştırma -> ham parçaların silinmesi -> yeniden analiz (ogg'den).

Gerçek konuşmacı modeli GitHub'dan indirilir (~26 MB). Ağ yoksa test atlanır.
"""

import time

import pytest

pytest.importorskip("sherpa_onnx")
pytest.importorskip("imageio_ffmpeg")

from testloglayici import store  # noqa: E402
from testloglayici.analysis import models, worker  # noqa: E402
from testloglayici.jsonio import read_json  # noqa: E402
from testloglayici.recorder import sources  # noqa: E402
from testloglayici.recorder.session import RecordingSession  # noqa: E402


@pytest.fixture
def speaker_model():
    try:
        models.download_speaker(lambda *a: None)
    except Exception as exc:  # pragma: no cover - ağ yok
        pytest.skip(f"Konuşmacı modeli indirilemedi: {exc}")


def test_full_pipeline(tmp_path, speaker_model, monkeypatch):
    monkeypatch.setenv("TESTLOGLAYICI_FAKE_ASR", "1")
    root = tmp_path / "kayitlar"
    d = store.create_test_dir(root, "Pompa Testi")
    sess = RecordingSession(d, "Pompa Testi", None, "small",
                            source_factory=lambda n: sources.FakeSource(speed=300), part_frames=16000 * 60)
    sess.start()
    time.sleep(1.5)
    sess.add_bookmark("vana")
    time.sleep(1.0)
    sess.stop()
    t = store.load_test(d)
    assert t["status"] == "recorded" and len(t["parts"]) >= 2

    assert worker.analyze(d) == 0
    a = read_json(d / store.ANALYSIS_FILE)
    assert a["segments"] and a["speakers"]
    assert (d / "tum_konusmalar.csv").exists()
    assert (d / f"{a['speakers'][0]['id']}.csv").exists()
    audio = store.audio_file(d)
    assert audio is not None and audio.stat().st_size > 1000
    assert not (d / store.RAW_DIR).exists()  # ham parçalar temizlendi
    st = read_json(d / store.WORK_DIR / "durum.json")
    assert st["stage"] == "done" and st["progress"] == 1.0
    # ses dosyası saatte ~10-15 MB bandında olmalı
    mb_per_hour = audio.stat().st_size / 1e6 / (store.total_audio_seconds(t) / 3600)
    assert mb_per_hour < 20

    # Yeniden analiz: ham parçalar yokken sıkıştırılmış sesten çalışabilmeli
    n_before = len(a["segments"])
    assert worker.analyze(d) == 0
    a2 = read_json(d / store.ANALYSIS_FILE)
    assert abs(len(a2["segments"]) - n_before) <= 2
    assert not (d / store.WORK_DIR / "yeniden").exists()
