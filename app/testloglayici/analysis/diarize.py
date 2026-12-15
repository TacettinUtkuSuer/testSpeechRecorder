"""Konuşmacı ayrıştırma: Sherpa-ONNX (WeSpeaker) ses vektörleri + global kümeleme.

Hesap, token veya lisans onayı gerekmez. Tüm konuşma satırlarının ses vektörleri test
sonunda TEK SEFERDE kümelendiği için 10 saatlik kayıtta da SPEAKER_00 baştan sona
aynı kişidir.

Akış:
  1. Her konuşma satırından (Whisper segmenti) 256 boyutlu ses vektörü çıkarılır.
  2. Güvenilir (>= 1.5 sn) satırlar ortalama bağlantılı (average linkage) hiyerarşik
     kümeleme ile gruplanır. Çok sayıda satırda bellek patlamasın diye iki aşamalı
     kümeleme yapılır (önce bloklar içinde mikro-küme, sonra global).
  3. Kısa satırlar en yakın küme merkezine atanır.
  4. Toplam konuşması çok kısa olan kümeler en yakın kümeye katılır.
  5. Kayıtlı ses profilleri ile kosinüs benzerliği karşılaştırılıp isim verilir.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import numpy as np

log = logging.getLogger(__name__)

MIN_EMB_SECONDS = 1.0
RELIABLE_SECONDS = 1.5
BLOCK_SIZE = 1000
TWO_STAGE_ABOVE = 2500
MIN_CLUSTER_SECONDS = 4.0
PROFILE_MATCH_THRESHOLD = 0.60

SPEAKER_COLORS = [
    "#4E9BFF", "#FF9F43", "#2ED47A", "#FF5C7A", "#B57BFF",
    "#00C2C7", "#FFD23F", "#A3A3A3", "#FF7AE0", "#7BD1FF",
    "#C8E35A", "#FFB3A7",
]


class EmbeddingExtractor:
    def __init__(self, model_path: Path, threads: int = 2) -> None:
        import sherpa_onnx

        cfg = sherpa_onnx.SpeakerEmbeddingExtractorConfig(
            model=str(model_path), num_threads=threads, provider="cpu"
        )
        if not cfg.validate():
            raise RuntimeError(f"Konuşmacı modeli geçersiz: {model_path}")
        self._ex = sherpa_onnx.SpeakerEmbeddingExtractor(cfg)
        self.dim = self._ex.dim

    def embed(self, samples: np.ndarray, sample_rate: int = 16000) -> np.ndarray:
        stream = self._ex.create_stream()
        stream.accept_waveform(sample_rate=sample_rate, waveform=np.ascontiguousarray(samples, dtype=np.float32))
        stream.input_finished()
        if not self._ex.is_ready(stream):
            return np.zeros(self.dim, dtype=np.float32)
        v = np.asarray(self._ex.compute(stream), dtype=np.float32)
        return normalize(v)


def normalize(v: np.ndarray) -> np.ndarray:
    v = np.asarray(v, dtype=np.float32)
    if v.ndim == 1:
        n = float(np.linalg.norm(v))
        return v / n if n > 1e-8 else v
    n = np.linalg.norm(v, axis=1, keepdims=True)
    n[n < 1e-8] = 1.0
    return v / n


def segment_window(audio: np.ndarray, start: float, end: float, sr: int = 16000) -> np.ndarray:
    """Segment sesini al; 1 sn'den kısaysa simetrik genişlet (vektör kalitesi için)."""
    dur = end - start
    if dur < MIN_EMB_SECONDS:
        pad = (MIN_EMB_SECONDS - dur) / 2
        start, end = start - pad, end + pad
    a = max(0, int(start * sr))
    b = min(audio.size, int(end * sr))
    return audio[a:b]


# ------------------------------------------------------------------ kümeleme

def _agglomerative(x: np.ndarray, threshold: float, n_clusters: int | None = None) -> np.ndarray:
    """Kosinüs mesafesi + ortalama bağlantı. Etiketler 0..k-1."""
    n = x.shape[0]
    if n == 0:
        return np.zeros(0, dtype=int)
    if n == 1:
        return np.zeros(1, dtype=int)
    from scipy.cluster.hierarchy import fcluster, linkage
    from scipy.spatial.distance import pdist

    d = pdist(x, metric="cosine")
    d = np.nan_to_num(np.clip(d, 0.0, 2.0), nan=1.0)
    z = linkage(d, method="average")
    if n_clusters:
        labels = fcluster(z, t=min(n_clusters, n), criterion="maxclust")
    else:
        labels = fcluster(z, t=threshold, criterion="distance")
    _, labels = np.unique(labels, return_inverse=True)
    return labels.astype(int)


def _centroids(x: np.ndarray, labels: np.ndarray, k: int) -> np.ndarray:
    c = np.zeros((k, x.shape[1]), dtype=np.float32)
    for i in range(k):
        m = labels == i
        if m.any():
            c[i] = x[m].mean(axis=0)
    return normalize(c)


def cluster(emb: np.ndarray, threshold: float, n_clusters: int | None = None) -> np.ndarray:
    n = emb.shape[0]
    if n <= TWO_STAGE_ABOVE:
        return _agglomerative(emb, threshold, n_clusters)
    # 1. aşama: zaman sırasına göre bloklarda sıkı mikro-kümeler
    micro_labels = np.zeros(n, dtype=int)
    micro_centroids = []
    offset = 0
    for s in range(0, n, BLOCK_SIZE):
        block = emb[s : s + BLOCK_SIZE]
        lab = _agglomerative(block, threshold * 0.6)
        k = int(lab.max()) + 1
        micro_centroids.append(_centroids(block, lab, k))
        micro_labels[s : s + BLOCK_SIZE] = lab + offset
        offset += k
    mc = np.vstack(micro_centroids)
    log.info("İki aşamalı kümeleme: %d satır -> %d mikro-küme", n, mc.shape[0])
    # 2. aşama: mikro-küme merkezleri üzerinde global kümeleme
    top = _agglomerative(mc, threshold, n_clusters)
    return top[micro_labels]


def diarize(
    embeddings: np.ndarray,
    durations: np.ndarray,
    threshold: float = 0.55,
    n_clusters: int | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """(etiketler, merkezler) döner. Etiketler ilk konuşma sırasına göre 0,1,2..."""
    n = embeddings.shape[0]
    if n == 0:
        return np.zeros(0, dtype=int), np.zeros((0, embeddings.shape[1] if embeddings.ndim == 2 else 256))
    emb = normalize(embeddings)
    valid = np.linalg.norm(embeddings, axis=1) > 1e-6
    reliable = valid & (durations >= RELIABLE_SECONDS)
    if reliable.sum() < 2:
        reliable = valid
    if reliable.sum() == 0:
        return np.zeros(n, dtype=int), emb[:1].copy()

    idx = np.where(reliable)[0]
    lab_r = cluster(emb[idx], threshold, n_clusters)
    k = int(lab_r.max()) + 1
    cents = _centroids(emb[idx], lab_r, k)

    # Tüm satırları en yakın merkeze ata (kısa satırlar dahil)
    labels = np.argmax(emb @ cents.T, axis=1)
    labels[reliable] = lab_r
    labels[~valid] = -1

    # Çok az konuşması olan kümeleri en yakın büyük kümeye kat (kullanıcı sayı verdiyse dokunma)
    if not n_clusters and k > 1:
        changed = True
        while changed and k > 1:
            changed = False
            totals = np.array([durations[labels == i].sum() for i in range(k)])
            small = [i for i in range(k) if totals[i] < MIN_CLUSTER_SECONDS]
            if not small:
                break
            i = min(small, key=lambda j: totals[j])
            sims = cents @ cents[i]
            sims[i] = -2
            j = int(np.argmax(sims))
            labels[labels == i] = j
            # yeniden numarala
            keep = [x for x in range(k) if x != i]
            remap = {old: new for new, old in enumerate(keep)}
            labels = np.array([remap.get(int(l), -1) if l >= 0 else -1 for l in labels])
            k -= 1
            m = labels >= 0
            cents = _centroids(emb[m], labels[m], k)
            changed = True

    # Kısa/geçersiz satırları (−1) komşu satırın konuşmacısına ver
    if (labels < 0).any():
        for i in np.where(labels < 0)[0]:
            labels[i] = labels[i - 1] if i > 0 and labels[i - 1] >= 0 else 0

    # İlk konuşma sırasına göre numarala: SPEAKER_00 ilk konuşan
    order: list[int] = []
    for l in labels:
        if int(l) not in order:
            order.append(int(l))
    remap = {old: new for new, old in enumerate(order)}
    labels = np.array([remap[int(l)] for l in labels], dtype=int)
    k = len(order)
    cents = _centroids(emb, labels, k)
    return labels, cents


def match_profiles(centroids: np.ndarray, profiles: dict[str, list[float]]) -> dict[int, tuple[str, float]]:
    """Küme merkezlerini kayıtlı ses profilleriyle eşleştirir (her isim en fazla bir kez)."""
    if not profiles or centroids.size == 0:
        return {}
    names = list(profiles.keys())
    p = normalize(np.array([profiles[n] for n in names], dtype=np.float32))
    if p.shape[1] != centroids.shape[1]:
        return {}
    sims = centroids @ p.T
    result: dict[int, tuple[str, float]] = {}
    pairs = sorted(
        ((float(sims[i, j]), i, j) for i in range(sims.shape[0]) for j in range(sims.shape[1])),
        reverse=True,
    )
    used_c, used_p = set(), set()
    for s, i, j in pairs:
        if s < PROFILE_MATCH_THRESHOLD:
            break
        if i in used_c or j in used_p:
            continue
        result[i] = (names[j], s)
        used_c.add(i)
        used_p.add(j)
    return result


def pick_samples(segments: list[dict[str, Any]], labels: np.ndarray, emb: np.ndarray, cents: np.ndarray,
                 want: float = 3.0) -> dict[int, dict[str, float]]:
    """Her konuşmacı için '3 sn örnek dinle' parçası: merkeze en benzer, yeterince uzun satır."""
    out: dict[int, dict[str, float]] = {}
    embn = normalize(emb)
    for k in range(cents.shape[0]):
        idx = [i for i in range(len(segments)) if labels[i] == k]
        if not idx:
            continue
        def score(i: int) -> float:
            dur = segments[i]["audio_end"] - segments[i]["audio_offset"]
            return float(embn[i] @ cents[k]) + (0.5 if dur >= want else dur / want * 0.5)
        best = max(idx, key=score)
        seg = segments[best]
        out[k] = {"audio_offset": seg["audio_offset"], "duration": min(want, max(1.0, seg["audio_end"] - seg["audio_offset"]))}
    return out
