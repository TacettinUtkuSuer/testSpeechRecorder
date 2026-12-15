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
