"""Bilgisayarın yerel ağ adresleri ve QR kodu (tablet/telefondan bağlanmak için)."""

from __future__ import annotations

import socket
from functools import lru_cache


def lan_ips() -> list[str]:
    ips: list[str] = []
    # Varsayılan rotadaki arayüz (paket gönderilmez)
    for probe in ("10.255.255.255", "192.168.255.255"):
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.settimeout(0.2)
            s.connect((probe, 1))
            ip = s.getsockname()[0]
            s.close()
            if ip and not ip.startswith("127.") and ip not in ips:
                ips.append(ip)
        except OSError:
            pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127.") and not ip.startswith("169.254.") and ip not in ips:
                ips.append(ip)
    except OSError:
        pass
    return ips


@lru_cache(maxsize=16)
def qr_svg(text: str) -> str:
    try:
        import segno

        return segno.make(text, error="m").svg_inline(scale=5, dark="#000", light="#fff", border=2)
    except Exception:
        return ""
