"""Çökme / elektrik kesintisi sonrası kurtarma.

Uygulama açılırken, durumu hâlâ "recording" olan testler yarıda kalmış demektir.
Her parçanın WAV başlığı dosya boyutundan onarılır, örnek sayıları düzeltilir ve
test analiz kuyruğuna alınır.
"""

from __future__ import annotations

import logging
from pathlib import Path

from .. import store
from .wavfile import repair

log = logging.getLogger(__name__)


def recover_test(test_dir: Path) -> bool:
    test = store.load_test(test_dir)
    if not test or test.get("status") != store.STATUS_RECORDING:
        return False
    log.warning("Yarım kalmış kayıt bulundu, onarılıyor: %s", test_dir.name)
    parts_ok = []
    for part in test.get("parts", []):
        path = test_dir / part["file"]
        frames = repair(path, store.SAMPLE_RATE) if path.exists() else 0
        if frames > 0:
            part["frames"] = frames
            part["closed"] = True
            parts_ok.append(part)
        else:
            log.warning("Kullanılamayan parça atlandı: %s", part["file"])
            try:
                path.unlink()
            except OSError:
                pass
    test["parts"] = parts_ok
    test["crash_recovered"] = True
    test["duration"] = round(store.test_duration(test), 3)
    if parts_ok:
        test["status"] = store.STATUS_RECORDED
    else:
        test["status"] = store.STATUS_ERROR
        test["error"] = "Kayıt yarıda kaldı ve kurtarılabilecek ses verisi bulunamadı."
    test.setdefault("events", []).append({
        "elapsed": test["duration"], "type": "crash_recovered",
        "message": "Uygulama beklenmedik şekilde kapandı; kayıt kurtarıldı.",
    })
    store.save_test(test_dir, test)
    log.info("Kurtarıldı: %s (%d parça, %.0f sn)", test_dir.name, len(parts_ok), test["duration"])
    return True


def recover_all(record_root: Path) -> int:
    n = 0
    if not record_root.exists():
        return 0
    for d in record_root.iterdir():
        if d.is_dir() and (d / store.TEST_FILE).exists():
            try:
                if recover_test(d):
                    n += 1
            except Exception:
                log.exception("Kurtarma başarısız: %s", d)
    return n
