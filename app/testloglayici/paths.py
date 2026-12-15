"""Uygulamanın kullandığı tüm dizinler (yalnızca standart kütüphane).

Program kodları  : C:\\Program Files\\TestLoglayici\\   (kurulum günceller)
Kullanıcı verisi : %LOCALAPPDATA%\\TestLoglayici\\       (kurulum ASLA silmez)
Test kayıtları   : C:\\Test_Kayitlari\\                 (config.json'dan değiştirilebilir)
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from . import APP_NAME

IS_WINDOWS = sys.platform == "win32"

# app/testloglayici/paths.py -> app/
APP_DIR = Path(__file__).resolve().parent.parent
# app/ -> kurulum kökü ({app}) ya da depo kökü
INSTALL_DIR = APP_DIR.parent


def data_dir() -> Path:
    override = os.environ.get("TESTLOGLAYICI_DATA_DIR")
    if override:
        base = Path(override)
    elif IS_WINDOWS:
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / APP_NAME
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / APP_NAME
    base.mkdir(parents=True, exist_ok=True)
    return base


def default_record_dir() -> Path:
    override = os.environ.get("TESTLOGLAYICI_RECORD_DIR")
    if override:
        return Path(override)
    if IS_WINDOWS:
        return Path("C:/Test_Kayitlari")
    return Path.home() / "Test_Kayitlari"


def logs_dir() -> Path:
    p = data_dir() / "logs"
    p.mkdir(parents=True, exist_ok=True)
    return p


def models_dir() -> Path:
    p = data_dir() / "models"
    p.mkdir(parents=True, exist_ok=True)
    return p


def profiles_dir() -> Path:
    p = data_dir() / "profiles"
    p.mkdir(parents=True, exist_ok=True)
    return p


def venv_dir() -> Path:
    return data_dir() / "venv"


def venv_python(windowed: bool = False) -> Path:
    v = venv_dir()
    if IS_WINDOWS:
        return v / "Scripts" / ("pythonw.exe" if windowed else "python.exe")
    return v / "bin" / "python"


def config_file() -> Path:
    return data_dir() / "config.json"


def install_info_file() -> Path:
    """Kurulum sihirbazının yazdığı dosya (port seçimi vb.)."""
    return INSTALL_DIR / "install.json"


def bundled_uv() -> Path | None:
    exe = "uv.exe" if IS_WINDOWS else "uv"
    p = INSTALL_DIR / "uv" / exe
    if p.exists():
        return p
    import shutil

    found = shutil.which("uv")
    return Path(found) if found else None


def requirements_dir() -> Path:
    return APP_DIR / "requirements"
