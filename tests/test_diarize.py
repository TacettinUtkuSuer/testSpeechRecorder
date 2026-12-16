import numpy as np
import pytest

pytest.importorskip("scipy")
from testloglayici.analysis import diarize  # noqa: E402


def _fake_embeddings(n_per, n_spk, dim=256, noise=0.15, seed=0):
    rng = np.random.default_rng(seed)
    centers = diarize.normalize(rng.standard_normal((n_spk, dim)))
    labels = np.repeat(np.arange(n_spk), n_per)
    rng.shuffle(labels)
    emb = centers[labels] + noise * rng.standard_normal((labels.size, dim)) / np.sqrt(dim) * 4
    return diarize.normalize(emb), labels


def _purity(pred, true):
    total = 0
    for k in np.unique(pred):
        total += np.bincount(true[pred == k]).max()
    return total / true.size


@pytest.mark.parametrize("n_per", [40, 1200])  # 1200*3 = 3600 > iki aşamalı kümeleme eşiği
def test_diarize_separates_speakers(n_per):
    emb, true = _fake_embeddings(n_per, 3)
    dur = np.full(true.size, 3.0, dtype=np.float32)
    labels, cents = diarize.diarize(emb, dur, threshold=0.55)
    assert cents.shape[0] == 3
    assert _purity(labels, true) > 0.98
    assert labels[0] == 0  # ilk konuşan SPEAKER_00


def test_fixed_speaker_count_and_short_segments():
    emb, true = _fake_embeddings(30, 2)
    dur = np.where(np.arange(true.size) % 5 == 0, 0.6, 3.0).astype(np.float32)
    labels, cents = diarize.diarize(emb, dur, threshold=0.55, n_clusters=2)
    assert cents.shape[0] == 2 and _purity(labels, true) > 0.95


def test_profile_matching_unique():
    emb, true = _fake_embeddings(20, 2)
    labels, cents = diarize.diarize(emb, np.full(true.size, 3.0), 0.55)
    profiles = {"Ahmet": cents[0].tolist(), "Mehmet": cents[1].tolist(), "Ayşe": (-cents[0]).tolist()}
    m = diarize.match_profiles(cents, profiles)
    assert m[0][0] == "Ahmet" and m[1][0] == "Mehmet"


def test_empty():
    labels, cents = diarize.diarize(np.zeros((0, 256), dtype=np.float32), np.zeros(0), 0.5)
    assert labels.size == 0 and cents.shape[0] == 0


def _words(spec):
    """spec: [(start, end, word)]"""
    return [{"start": a, "end": b, "word": w} for a, b, w in spec]


def test_split_on_pauses():
    from testloglayici.analysis.asr import split_on_pauses

    seg = {"start": 0.0, "end": 5.0, "text": "x",
           "words": _words([(0.0, 0.4, " basınç"), (0.5, 0.9, " tamam"), (2.5, 2.9, " evet"), (3.0, 3.4, " devam")])}
    parts = split_on_pauses(seg)
    assert [p["text"] for p in parts] == ["basınç tamam", "evet devam"]
    assert parts[1]["start"] == 2.5


def test_refine_segment_splits_on_speaker_change():
    words = _words([(t, t + 0.4, f" k{i}") for i, t in enumerate(np.arange(0.0, 6.0, 0.5))])
    seg = {"start": 0.0, "end": 6.0, "text": "", "words": words}
    windows = diarize.segment_windows(0.0, 6.0)
    win_labels = [0 if (a + b) / 2 < 3.0 else 1 for a, b in windows]
    out = diarize.refine_segment(seg, 0, windows, win_labels)
    assert [lab for _, lab, _ in out] == [0, 1]
    assert all(split for _, _, split in out)
    assert out[0][0]["text"].startswith("k0") and out[1][0]["text"].endswith("k11")


def test_refine_segment_ignores_single_window_noise():
    words = _words([(t, t + 0.4, " a") for t in np.arange(0.0, 6.0, 0.5)])
    seg = {"start": 0.0, "end": 6.0, "text": "", "words": words}
    windows = diarize.segment_windows(0.0, 6.0)
    win_labels = [0] * len(windows)
    win_labels[3] = 1  # tek pencerelik sapma
    out = diarize.refine_segment(seg, 0, windows, win_labels)
    assert len(out) == 1 and out[0][1] == 0 and not out[0][2]
