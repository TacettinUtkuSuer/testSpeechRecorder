"""Donanım taraması (yalnızca standart kütüphane): NVIDIA GPU var mı?"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys

log = logging.getLogger(__name__)

# CUDA 12 çalışma zamanı en az R525 sürücü ister.
MIN_DRIVER_MAJOR = 525


def _nvidia_smi() -> str | None:
    exe = shutil.which("nvidia-smi")
    if exe:
        return exe
    if sys.platform == "win32":
        for p in (
            os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "nvidia-smi.exe"),
            r"C:\Program Files\NVIDIA Corporation\NVSMI\nvidia-smi.exe",
        ):
            if os.path.exists(p):
                return p
    return None


def detect_nvidia() -> dict:
    info = {"gpu": False, "name": None, "driver": None, "vram_mb": 0, "reason": ""}
    if os.environ.get("TESTLOGLAYICI_FORCE_CPU") == "1":
        info["reason"] = "CPU zorlandı (TESTLOGLAYICI_FORCE_CPU=1)"
        return info
    exe = _nvidia_smi()
    if not exe:
        info["reason"] = "NVIDIA GPU bulunamadı"
        return info
    try:
        flags = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW
        out = subprocess.run(
            [exe, "--query-gpu=name,driver_version,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=15, creationflags=flags,
        )
        line = (out.stdout or "").strip().splitlines()[0] if out.returncode == 0 and out.stdout.strip() else ""
        if not line:
            info["reason"] = "nvidia-smi yanıt vermedi"
            return info
        name, driver, mem = [x.strip() for x in line.split(",")[:3]]
        info.update(name=name, driver=driver, vram_mb=int(float(mem or 0)))
        major = int(driver.split(".")[0]) if driver else 0
        if major < MIN_DRIVER_MAJOR:
            info["reason"] = f"NVIDIA sürücüsü eski ({driver}); CUDA 12 için {MIN_DRIVER_MAJOR}+ gerekli"
            return info
        info["gpu"] = True
        info["reason"] = f"{name} ({info['vram_mb']} MB)"
    except Exception as exc:
        info["reason"] = f"GPU sorgulanamadı: {exc}"
    return info


def recommended_model(hw: dict) -> str:
    """Türkçede en yüksek doğruluk large-v3-turbo'dadır. CPU'da da medium ile benzer
    hızda çalışır (kodlayıcısı büyük ama çözücüsü 4 katmanlı), bu yüzden her donanımda önerilir."""
    return "large-v3-turbo"
