"""Kalıcı ayarlar: %LOCALAPPDATA%\\TestLoglayici\\config.json (yalnızca standart kütüphane)."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

from . import paths
from .jsonio import read_json, write_json

DEFAULT_PORT = 8765

DEFAULT_GLOSSARY = [
    "kavitasyon", "bar", "debi", "bypass", "manometre", "RPM", "pompa", "vana",
    "basınç", "sıcaklık", "termokupl", "hidrolik", "pnömatik", "kompresör",
    "akış", "litre/dakika", "kaçak", "titreşim", "rulman", "conta", "salmastra",
    "regülatör", "emniyet valfi", "debimetre", "tork", "devir", "frekans",
    "invertör", "sensör", "DAQ", "kalibrasyon", "piston", "silindir", "nozul",
]

DEFAULTS: dict[str, Any] = {
    "port": DEFAULT_PORT,
    "record_dir": None,  # None -> paths.default_record_dir()
    "model": None,  # None -> donanıma göre seçilir (setup sırasında yazılır)
    "language": "tr",
    "device": None,  # seçili mikrofon adı; None -> varsayılan
    "glossary": DEFAULT_GLOSSARY,
    "diarization_threshold": 0.55,
    "open_browser_on_start": True,
    "install_id": None,
}

MODEL_CHOICES = {
    "small": "Hızlı (small)",
    "medium": "Dengeli (medium)",
    "large-v3-turbo": "Yüksek Doğruluk (large-v3-turbo)",
}

_lock = threading.Lock()


def load() -> dict[str, Any]:
    with _lock:
        data = read_json(paths.config_file(), default={}) or {}
        merged = dict(DEFAULTS)
        if isinstance(data, dict):
            merged.update(data)
        for k, v in DEFAULTS.items():
            if merged.get(k) is None and v is not None:
                merged[k] = v
        return merged


def save(cfg: dict[str, Any]) -> None:
    with _lock:
        write_json(paths.config_file(), cfg, backup=True)


def update(**changes: Any) -> dict[str, Any]:
    cfg = load()
    cfg.update(changes)
    save(cfg)
    return cfg


def record_dir(cfg: dict[str, Any] | None = None) -> Path:
    cfg = cfg or load()
    p = Path(cfg.get("record_dir") or paths.default_record_dir())
    p.mkdir(parents=True, exist_ok=True)
    return p


def apply_install_info() -> dict[str, Any]:
    """Kurulum sihirbazında seçilen portu config.json'a taşır.

    Kurulum yönetici yetkisiyle çalıştığı için kullanıcının %LOCALAPPDATA% dizinine
    güvenle yazamaz; bunun yerine {app}\\install.json yazar. Her yeni kurulumda
    (install_id değişince) port buradan alınır, diğer ayarlar korunur.
    """
    cfg = load()
    info = read_json(paths.install_info_file(), default=None)
    if isinstance(info, dict) and info.get("install_id") and info.get("install_id") != cfg.get("install_id"):
        try:
            port = int(info.get("port", DEFAULT_PORT))
            if 1 <= port <= 65535:
                cfg["port"] = port
        except (TypeError, ValueError):
            pass
        cfg["install_id"] = info.get("install_id")
        save(cfg)
    elif not paths.config_file().exists():
        save(cfg)
    return cfg


def glossary_prompt(glossary: list[str], max_chars: int = 600) -> str:
    """Whisper'a verilecek terim listesi. Whisper istem sınırı (~224 token) aşılmasın diye kırpılır."""
    words: list[str] = []
    total = 0
    for w in glossary:
        w = str(w).strip()
        if not w:
            continue
        if total + len(w) + 2 > max_chars:
            break
        words.append(w)
        total += len(w) + 2
    return ", ".join(words)
