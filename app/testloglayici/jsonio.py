"""Atomik JSON okuma/yazma: yazma sırasında elektrik kesilse bile dosya bozulmaz."""

from __future__ import annotations

import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any


def read_json(path: Path, default: Any = None) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default
    except (OSError, ValueError):
        # Bozuk dosya: yedeği varsa onu dene
        bak = Path(str(path) + ".bak")
        try:
            with open(bak, "r", encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return default


def write_json(path: Path, data: Any, backup: bool = False) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        if os.name != "nt":
            os.chmod(tmp, 0o644)
        if backup and path.exists():
            try:
                os.replace(path, str(path) + ".bak")
            except OSError:
                pass
        _replace_with_retry(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _replace_with_retry(src: str, dst: Path) -> None:
    # Windows'ta antivirüs/indeksleyici dosyayı anlık kilitleyebilir.
    for attempt in range(10):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == 9:
                raise
            time.sleep(0.05 * (attempt + 1))
