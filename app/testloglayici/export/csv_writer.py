"""Excel uyumlu CSV çıktıları (yalnızca standart kütüphane).

* utf-8-sig (UTF-8 BOM): Excel'de çift tıklayınca ş, ğ, ü, ö, ç, İ bozulmaz.
* Noktalı virgül (;) ayırıcı: Türkçe Windows/Excel'in varsayılan liste ayırıcısı.
* tum_konusmalar.csv : Saat ; Gecen_Sure ; Konusmaci ; Metin (kronolojik, işaretçiler dahil)
* <Konusmaci>.csv    : her konuşmacının yalnızca kendi satırları
"""

from __future__ import annotations

import csv
import logging
import os
import tempfile
from pathlib import Path
from typing import Any

from .. import store

log = logging.getLogger(__name__)

HEADER = ["Saat", "Gecen_Sure", "Konusmaci", "Metin"]
BOOKMARK_LABEL = "İŞARETÇİ"


class CsvLockedError(RuntimeError):
    pass


def speaker_names(analysis: dict[str, Any]) -> dict[str, str]:
    return {s["id"]: (s.get("name") or "").strip() or s["id"] for s in analysis.get("speakers", [])}


def _excel_safe(text: str) -> str:
    # Excel formül enjeksiyonunu önle (=, +, -, @ ile başlayan metinler)
    if text and text[0] in "=+-@":
        return "'" + text
    return text


def _write_csv(path: Path, rows: list[list[str]]) -> None:
    fd, tmp = tempfile.mkstemp(prefix=".tmp_", suffix=".csv", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f, delimiter=";", quoting=csv.QUOTE_MINIMAL, lineterminator="\r\n")
            w.writerow(HEADER)
            w.writerows(rows)
        try:
            os.replace(tmp, path)
        except PermissionError as exc:
            raise CsvLockedError(
                f"'{path.name}' dosyası başka bir programda (ör. Excel) açık. Kapatıp tekrar deneyin."
            ) from exc
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass


def export(test_dir: Path, analysis: dict[str, Any], bookmarks: list[dict[str, Any]] | None = None) -> list[str]:
    """CSV dosyalarını (yeniden) üretir ve üretilen dosya adlarını döner."""
    names = speaker_names(analysis)
    rows_all: list[tuple[float, list[str]]] = []
    by_name: dict[str, list[list[str]]] = {}

    for seg in analysis.get("segments", []):
        name = names.get(seg["speaker"], seg["speaker"])
        row = [seg["clock"], store.format_elapsed(seg["start_elapsed"]), name, _excel_safe(seg["text"])]
        rows_all.append((seg["start_elapsed"], row))
        by_name.setdefault(name, []).append(row)

    for i, bm in enumerate(bookmarks or [], 1):
        note = (bm.get("note") or "").strip()
        text = f"İşaretçi #{i}" + (f" - {note}" if note else "")
        rows_all.append((float(bm["elapsed"]), [bm.get("clock", ""), store.format_elapsed(bm["elapsed"]),
                                                 BOOKMARK_LABEL, _excel_safe(text)]))

    rows_all.sort(key=lambda r: r[0])
    produced = [store.ALL_CSV]
    _write_csv(test_dir / store.ALL_CSV, [r for _, r in rows_all])

    used_files: set[str] = {store.ALL_CSV.lower()}
    for name, rows in by_name.items():
        fname = store.safe_file_name(name) + ".csv"
        base = fname[:-4]
        n = 2
        while fname.lower() in used_files:
            fname = f"{base}_{n}.csv"
            n += 1
        used_files.add(fname.lower())
        _write_csv(test_dir / fname, rows)
        produced.append(fname)

    # Eski isimlerle üretilmiş ve artık kullanılmayan konuşmacı CSV'lerini kaldır
    for old in analysis.get("csv_files", []) or []:
        if old.lower() not in used_files:
            try:
                (test_dir / old).unlink()
            except FileNotFoundError:
                pass
            except OSError:
                log.warning("Eski CSV silinemedi (açık olabilir): %s", old)
    return produced
