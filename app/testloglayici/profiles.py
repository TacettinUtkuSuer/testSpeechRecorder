"""Ses profilleri (kişi -> 256 boyutlu ses vektörü). Hafif: yalnızca numpy.

Kaynaklar:
  * Test öncesi 5 sn'lik ses tanıtma kaydı
  * Test sonunda isimlendirilen konuşmacının küme merkezi ("Ses profilini kaydet")
Sonraki testlerde kosinüs benzerliğiyle otomatik isimlendirme yapılır.
"""

from __future__ import annotations

import threading
from datetime import datetime
from typing import Any

import numpy as np

from . import paths
from .jsonio import read_json, write_json

_lock = threading.Lock()


def _file():
    return paths.profiles_dir() / "profiles.json"


def _load() -> dict[str, Any]:
    data = read_json(_file(), default=None)
    if not isinstance(data, dict) or "profiles" not in data:
        data = {"version": 1, "profiles": {}}
    return data


def list_profiles() -> list[dict[str, Any]]:
    with _lock:
        data = _load()
    return [
        {"name": n, "updated": p.get("updated"), "samples": p.get("samples", 1)}
        for n, p in sorted(data["profiles"].items(), key=lambda kv: kv[0].lower())
    ]


def embeddings() -> dict[str, list[float]]:
    with _lock:
        data = _load()
    return {n: p["embedding"] for n, p in data["profiles"].items() if p.get("embedding")}


def add(name: str, embedding: list[float] | np.ndarray, weight: int = 1) -> None:
    name = (name or "").strip()
    if not name:
        raise ValueError("İsim boş olamaz")
    v = np.asarray(embedding, dtype=np.float32)
    n = float(np.linalg.norm(v))
    if n < 1e-6:
        raise ValueError("Geçersiz ses vektörü")
    v = v / n
    with _lock:
        data = _load()
        old = data["profiles"].get(name)
        if old and old.get("embedding") and len(old["embedding"]) == v.size:
            # Eski profil ile ağırlıklı ortalama: profil zamanla güçlenir
            k = int(old.get("samples", 1))
            merged = np.asarray(old["embedding"], dtype=np.float32) * k + v * weight
            merged /= max(float(np.linalg.norm(merged)), 1e-6)
            v = merged
            samples = k + weight
        else:
            samples = weight
        data["profiles"][name] = {
            "embedding": [round(float(x), 6) for x in v],
            "updated": datetime.now().isoformat(timespec="seconds"),
            "samples": min(samples, 20),
        }
        write_json(_file(), data, backup=True)


def delete(name: str) -> bool:
    with _lock:
        data = _load()
        if name in data["profiles"]:
            del data["profiles"][name]
            write_json(_file(), data, backup=True)
            return True
    return False
