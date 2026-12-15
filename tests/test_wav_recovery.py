import numpy as np

from testloglayici import store
from testloglayici.recorder import recovery, wavfile


def test_wav_roundtrip_and_header(tmp_path):
    p = tmp_path / "a.wav"
    w = wavfile.WavWriter(p)
    x = (np.sin(np.arange(16000) / 10) * 0.5).astype(np.float32)
    w.write(wavfile.float_to_int16(x))
    w.close()
    import wave

    with wave.open(str(p)) as r:  # standart okuyucu açabilmeli
        assert r.getframerate() == 16000 and r.getnchannels() == 1 and r.getnframes() == 16000
    y = wavfile.read_float32(p)
    assert np.allclose(x, y, atol=1e-4)
    assert wavfile.read_float32(p, 100, 50).size == 50


def test_repair_crashed_wav(tmp_path):
    p = tmp_path / "part_001.wav"
    w = wavfile.WavWriter(p)
    w.write(np.ones(8000, dtype=np.int16))
    w._f.write(b"\x01")  # yarım örnek (kesinti anı)
    w._f.close()  # sync/close YOK: başlık 0 bayt diyor
    assert wavfile.repair(p) == 8000
    import wave

    with wave.open(str(p)) as r:
        assert r.getnframes() == 8000


def test_recover_test_folder(tmp_path):
    d = store.create_test_dir(tmp_path, "Kesinti")
    w = wavfile.WavWriter(d / "ham_parcalar/part_001.wav")
    w.write(np.zeros(16000 * 3, dtype=np.int16))
    w._f.close()
    store.save_test(d, {"name": "Kesinti", "status": "recording", "start_wall": "2026-01-01T10:00:00",
                        "parts": [{"file": "ham_parcalar/part_001.wav", "start_elapsed": 0, "frames": 0},
                                  {"file": "ham_parcalar/part_002.wav", "start_elapsed": 3, "frames": 0}]})
    assert recovery.recover_all(tmp_path) == 1
    t = store.load_test(d)
    assert t["status"] == "recorded" and t["crash_recovered"]
    assert [p["frames"] for p in t["parts"]] == [48000]
