"""Test klasörleri ve test.json yönetimi (yalnızca standart kütüphane).

Klasör yapısı:
    C:\\Test_Kayitlari\\2026-12-15_13-58_Pompa_Basinc_Testi\\
        test.json              meta veri, parça zamanları, işaretçiler, durum
        ham_parcalar\\part_001.wav ...   (analizden sonra silinir)
        ses_kaydi.ogg          sıkıştırılmış birleşik ses
        tum_konusmalar.csv
        <Konusmaci>.csv
        analiz.json            konuşma satırları ve konuşmacılar (arayüz için)
        _analiz_veri\\          analiz ara dosyaları (kaldığı yerden devam için)
"""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .jsonio import read_json, write_json

SAMPLE_RATE = 16000
PART_SECONDS = 15 * 60
PART_FRAMES = SAMPLE_RATE * PART_SECONDS

TEST_FILE = "test.json"
ANALYSIS_FILE = "analiz.json"
RAW_DIR = "ham_parcalar"
WORK_DIR = "_analiz_veri"
AUDIO_FILE_BASE = "ses_kaydi"
ALL_CSV = "tum_konusmalar.csv"

STATUS_RECORDING = "recording"
STATUS_RECORDED = "recorded"  # analiz kuyruğunda
STATUS_ANALYZING = "analyzing"
STATUS_DONE = "done"
STATUS_ERROR = "error"

_TR_MAP = str.maketrans({
    "ş": "s", "Ş": "S", "ğ": "g", "Ğ": "G", "ü": "u", "Ü": "U",
    "ö": "o", "Ö": "O", "ç": "c", "Ç": "C", "ı": "i", "İ": "I",
})

_WIN_RESERVED = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


def safe_folder_name(name: str, max_len: int = 60) -> str:
    """Klasör adı için güvenli ASCII ad: 'Pompa Basınç Testi' -> 'Pompa_Basinc_Testi'."""
    s = (name or "").strip().translate(_TR_MAP)
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii")
    s = re.sub(r"[^A-Za-z0-9._-]+", "_", s).strip("._-")
    s = re.sub(r"_+", "_", s)[:max_len].strip("._-")
    return s or "Test"


def safe_file_name(name: str, max_len: int = 80) -> str:
    """Dosya adı için güvenli ad; Türkçe karakterler korunur (Ahmet Çelik.csv)."""
    s = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", (name or "").strip())
    s = s.strip(". ")[:max_len].strip(". ")
    if not s or s.upper() in _WIN_RESERVED:
        s = f"_{s}" if s else "Konusmaci"
    return s


def format_elapsed(seconds: float) -> str:
    seconds = max(0, int(seconds))
    return f"{seconds // 3600:02d}:{(seconds % 3600) // 60:02d}:{seconds % 60:02d}"


def format_clock(start_wall: str, elapsed: float) -> str:
    try:
        t = datetime.fromisoformat(start_wall) + timedelta(seconds=elapsed)
        return t.strftime("%H:%M:%S")
    except (TypeError, ValueError):
        return ""


def create_test_dir(record_root: Path, test_name: str, now: datetime | None = None) -> Path:
    now = now or datetime.now()
    base = f"{now:%Y-%m-%d_%H-%M}_{safe_folder_name(test_name)}"
    path = record_root / base
    i = 2
    while path.exists():
        path = record_root / f"{base}_{i}"
        i += 1
    (path / RAW_DIR).mkdir(parents=True)
    return path


def load_test(test_dir: Path) -> dict[str, Any] | None:
    data = read_json(test_dir / TEST_FILE, default=None)
    if isinstance(data, dict):
        data["id"] = test_dir.name
        return data
    return None


def save_test(test_dir: Path, data: dict[str, Any]) -> None:
    data = dict(data)
    data["id"] = test_dir.name
    write_json(test_dir / TEST_FILE, data, backup=True)


def part_audio_offsets(test: dict[str, Any]) -> list[float]:
    """Her parçanın birleşik ses dosyasındaki (ses_kaydi.ogg) başlangıç saniyesi."""
    offsets, acc = [], 0
    for p in test.get("parts", []):
        offsets.append(acc / SAMPLE_RATE)
        acc += int(p.get("frames", 0))
    return offsets


def total_audio_seconds(test: dict[str, Any]) -> float:
    return sum(int(p.get("frames", 0)) for p in test.get("parts", [])) / SAMPLE_RATE


def test_duration(test: dict[str, Any]) -> float:
    """Testin gerçek süresi (kopma boşlukları dahil)."""
    parts = test.get("parts", [])
    if not parts:
        return float(test.get("duration") or 0.0)
    last = parts[-1]
    end = float(last.get("start_elapsed", 0.0)) + int(last.get("frames", 0)) / SAMPLE_RATE
    return max(end, float(test.get("duration") or 0.0))


def audio_file(test_dir: Path) -> Path | None:
    for ext in (".ogg", ".mp3"):
        p = test_dir / f"{AUDIO_FILE_BASE}{ext}"
        if p.exists() and p.stat().st_size > 0:
            return p
    return None


def resolve_test_dir(record_root: Path, test_id: str) -> Path | None:
    """Dizin geçişi (path traversal) saldırısına karşı güvenli çözümleme."""
    if not test_id or "/" in test_id or "\\" in test_id or test_id in (".", "..") or ":" in test_id:
        return None
    p = (record_root / test_id).resolve()
    try:
        p.relative_to(record_root.resolve())
    except ValueError:
        return None
    if not (p / TEST_FILE).exists():
        return None
    return p


def list_tests(record_root: Path) -> list[dict[str, Any]]:
    out = []
    if not record_root.exists():
        return out
    for d in record_root.iterdir():
        if not d.is_dir():
            continue
        t = load_test(d)
        if t is None:
            continue
        out.append(t)
    out.sort(key=lambda t: t.get("start_wall") or "", reverse=True)
    return out
