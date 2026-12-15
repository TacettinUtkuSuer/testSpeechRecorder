"""İlk kurulum (yalnızca standart kütüphane): izole Python ortamı + kütüphaneler + modeller.

Başlatıcı (launcher.pyw), sanal ortam yoksa veya güncel değilse bunu çalıştırır.
Kurulum sırasında aynı port üzerinden küçük bir web sayfası adım adım ilerlemeyi
gösterir; bittiğinde sayfa kendiliğinden asıl uygulamaya geçer.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from . import __version__, config, hardware, paths
from .jsonio import read_json, write_json

log = logging.getLogger("setup")

MARKER = ".testloglayici_ortam.json"
_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0

NETWORK_HINT = (
    "İnternet bağlantısı kurulamadı veya kurumsal güvenlik duvarı/proxy indirmeyi engelledi. "
    "Bilgi işlem (BT) ekibinizden şu adreslere HTTPS (443) erişimi isteyin: "
    "pypi.org, files.pythonhosted.org, huggingface.co, *.hf.co, github.com, "
    "objects.githubusercontent.com, release-assets.githubusercontent.com. "
    "Proxy kullanılıyorsa HTTPS_PROXY ortam değişkeni tanımlanmalıdır. "
    "Sorun giderildikten sonra 'Tekrar Dene' düğmesine basın; inen dosyalar tekrar indirilmez."
)
_NET_WORDS = ("dns", "connect", "timed out", "timeout", "certificate", "ssl", "tls", "proxy", "network",
              "unreachable", "getaddrinfo", "name resolution", "error sending request", "connection", "403", "407")

STEPS = [
    ("hardware", "Donanım taraması (NVIDIA GPU)"),
    ("venv", "İzole Python ortamı oluşturuluyor"),
    ("packages", "Kütüphaneler indiriliyor ve kuruluyor"),
    ("verify", "Kurulum doğrulanıyor"),
    ("models", "Yapay zeka modelleri indiriliyor"),
]


def lock_file(gpu: bool) -> Path:
    return paths.requirements_dir() / ("lock-gpu.txt" if gpu else "lock-cpu.txt")


def expected_marker(gpu: bool) -> dict[str, Any]:
    lf = lock_file(gpu)
    sha = hashlib.sha256(lf.read_bytes()).hexdigest()[:16] if lf.exists() else "?"
    return {"lock": sha, "variant": "gpu" if gpu else "cpu", "python": sys.version.split()[0]}


def environment_ok(hw: dict[str, Any]) -> bool:
    py = paths.venv_python()
    if not py.exists():
        return False
    marker = read_json(paths.venv_dir() / MARKER, default=None)
    if not isinstance(marker, dict):
        return False
    exp = expected_marker(bool(hw.get("gpu")))
    return all(marker.get(k) == v for k, v in exp.items())


class Setup:
    def __init__(self, hw: dict[str, Any]) -> None:
        self.hw = hw
        self.lock = threading.Lock()
        self.state: dict[str, Any] = {
            "version": __version__,
            "steps": [{"id": sid, "title": title, "status": "pending", "detail": ""} for sid, title in STEPS],
            "status": "running",  # running | error | done
            "error": None,
            "hint": None,
            "can_skip_models": False,
            "log": [],
            "progress": None,
        }
        self.done = threading.Event()
        self._retry = threading.Event()
        self._skip_models = False

    # ---------------------------------------------------------------- durum
    def _step(self, sid: str, status: str, detail: str = "") -> None:
        with self.lock:
            for s in self.state["steps"]:
                if s["id"] == sid:
                    s["status"] = status
                    if detail:
                        s["detail"] = detail
            self.state["progress"] = None

    def _log(self, line: str) -> None:
        line = line.rstrip()
        if not line:
            return
        log.info("%s", line)
        with self.lock:
            self.state["log"] = (self.state["log"] + [line[-300:]])[-14:]

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            return json.loads(json.dumps(self.state))

    def retry(self) -> None:
        self._retry.set()

    def skip_models(self) -> None:
        self._skip_models = True
        self._retry.set()

    # ---------------------------------------------------------------- çalıştırma
    def _env(self) -> dict[str, str]:
        env = dict(os.environ)
        env.update({
            "UV_CACHE_DIR": str(paths.data_dir() / "uv-cache"),
            "UV_PYTHON_DOWNLOADS": "never",
            "UV_SYSTEM_CERTS": "1",  # Windows sertifika deposu (kurumsal SSL denetimi)
            "UV_LINK_MODE": "copy",
            "UV_HTTP_TIMEOUT": "180",
            "UV_NO_PROGRESS": "1",
            "PYTHONPATH": str(paths.APP_DIR),
            "PYTHONIOENCODING": "utf-8",
        })
        return env

    def _run(self, cmd: list[str]) -> tuple[int, str]:
        self._log("$ " + " ".join(Path(c).name if i == 0 else c for i, c in enumerate(cmd)))
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=self._env(),
                                cwd=str(paths.APP_DIR), text=True, encoding="utf-8", errors="replace",
                                creationflags=_NO_WINDOW)
        out: list[str] = []
        assert proc.stdout is not None
        for line in proc.stdout:
            out.append(line)
            self._log(line)
        return proc.wait(), "".join(out[-60:])

    def _fail(self, sid: str, message: str, output: str = "", can_skip: bool = False) -> None:
        low = (message + " " + output).lower()
        network_step = sid in ("venv", "packages", "models")
        hint = NETWORK_HINT if network_step and any(w in low for w in _NET_WORDS) else None
        self._step(sid, "error", message)
        with self.lock:
            self.state.update(status="error", error=message, hint=hint, can_skip_models=can_skip)
        log.error("Kurulum adımı başarısız (%s): %s", sid, message)

    def run(self) -> None:
        while True:
            self._retry.clear()
            with self.lock:
                self.state.update(status="running", error=None, hint=None, can_skip_models=False)
            try:
                ok = self._run_steps()
            except Exception as exc:
                log.exception("Kurulum hatası")
                self._fail("packages", f"Beklenmeyen hata: {exc}")
                ok = False
            if ok:
                with self.lock:
                    self.state["status"] = "done"
                self.done.set()
                return
            self._retry.wait()

    def _run_steps(self) -> bool:
        gpu = bool(self.hw.get("gpu"))
        self._step("hardware", "done", self.hw.get("reason") or ("NVIDIA GPU bulundu" if gpu else "CPU modu"))

        uv = paths.bundled_uv()
        if uv is None:
            self._fail("venv", "uv aracı bulunamadı. Lütfen uygulamayı yeniden kurun.")
            return False

        venv = paths.venv_dir()
        exp = expected_marker(gpu)
        if not environment_ok(self.hw):
            # ---------------------------------------------- 1) sanal ortam
            self._step("venv", "running")
            marker = read_json(venv / MARKER, default={}) or {}
            if venv.exists() and (marker.get("python") != exp["python"] or not paths.venv_python().exists()):
                self._log("Python sürümü değişmiş; ortam yeniden oluşturuluyor")
                shutil.rmtree(venv, ignore_errors=True)
            base_py = Path(sys.executable)
            if base_py.name.lower() == "pythonw.exe":
                base_py = base_py.with_name("python.exe")
            rc, out = self._run([str(uv), "venv", "--python", str(base_py), "--allow-existing", str(venv)])
            if rc != 0:
                self._fail("venv", "Python ortamı oluşturulamadı", out)
                return False
            self._step("venv", "done", str(venv))

            # ---------------------------------------------- 2) paketler
            self._step("packages", "running",
                       "GPU (CUDA) paketleri dahil ~2.5 GB" if gpu else "CPU paketleri ~400 MB")
            rc, out = self._run([str(uv), "pip", "sync", "--python", str(paths.venv_python()), str(lock_file(gpu))])
            if rc != 0:
                self._fail("packages", "Kütüphaneler indirilemedi", out)
                return False
            self._step("packages", "done", "Kütüphaneler kuruldu")
        else:
            self._step("venv", "done", "Mevcut ortam kullanılıyor")
            self._step("packages", "done", "Güncel")

        # ---------------------------------------------- 3) doğrulama
        self._step("verify", "running")
        rc, out = self._run([str(paths.venv_python()), "-c",
                             "import numpy, fastapi, uvicorn, sounddevice, soxr, PIL, segno, psutil, "
                             "faster_whisper, ctranslate2, sherpa_onnx, scipy, imageio_ffmpeg; print('OK')"])
        if rc != 0:
            # Bozuk ortam: işaretçiyi sil ki bir sonraki denemede yeniden kurulsun
            try:
                (venv / MARKER).unlink()
            except OSError:
                pass
            self._fail("verify", "Kurulum doğrulanamadı (eksik/bozuk kütüphane). Tekrar deneyin.", out)
            return False
        write_json(venv / MARKER, {**exp, "app_version": __version__, "installed": time.strftime("%Y-%m-%d %H:%M:%S")})
        self._step("verify", "done", "Tüm kütüphaneler çalışıyor")
        subprocess.run([str(uv), "cache", "prune"], env=self._env(), capture_output=True, creationflags=_NO_WINDOW)

        # ---------------------------------------------- 4) modeller
        cfg = config.load()
        model = cfg.get("model") or hardware.recommended_model(self.hw)
        if not cfg.get("model"):
            config.update(model=model)
        if self._skip_models:
            self._step("models", "skipped", "Atlandı — ilk analizde otomatik indirilecek")
            return True
        self._step("models", "running", f"Konuşma tanıma: {model} + konuşmacı modeli")
        pf = paths.data_dir() / "setup_models.json"
        try:
            pf.unlink()
        except OSError:
            pass
        proc = subprocess.Popen(
            [str(paths.venv_python()), "-m", "testloglayici.analysis.models", "--speaker", "--whisper", model,
             "--progress-file", str(pf)],
            env=self._env(), cwd=str(paths.APP_DIR), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=_NO_WINDOW,
        )
        while proc.poll() is None:
            st = read_json(pf, default=None)
            if isinstance(st, dict) and st.get("total"):
                with self.lock:
                    self.state["progress"] = {"done": st.get("done", 0), "total": st.get("total", 1),
                                              "message": st.get("message", "")}
            time.sleep(0.5)
        st = read_json(pf, default={}) or {}
        if proc.returncode != 0:
            self._fail("models", f"Model indirilemedi: {st.get('error') or 'bilinmeyen hata'}",
                       st.get("error") or "", can_skip=True)
            return False
        self._step("models", "done", f"{model} hazır")
        return True


# ---------------------------------------------------------------- web sayfası

def serve(setup: Setup, port: int) -> ThreadingHTTPServer:
    page = (Path(__file__).resolve().parent / "web" / "setup.html").read_text(encoding="utf-8")
    page = page.replace("{{VERSION}}", __version__)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # sessiz
            pass

        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path.startswith("/api/setup/status"):
                self._send(200, json.dumps(setup.snapshot(), ensure_ascii=False).encode("utf-8"), "application/json")
            elif self.path.startswith("/api/ping"):
                self._send(503, b'{"setup": true}', "application/json")
            else:
                self._send(200, page.encode("utf-8"), "text/html; charset=utf-8")

        def do_POST(self):
            if self.path.startswith("/api/setup/retry"):
                setup.retry()
            elif self.path.startswith("/api/setup/skip-models"):
                setup.skip_models()
            self._send(200, b'{"ok": true}', "application/json")

    # Windows: SO_REUSEADDR baska surecin portu ele gecirmesine izin verir; yalnizca POSIX icin ac
    ThreadingHTTPServer.allow_reuse_address = os.name != "nt"
    httpd = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, name="setup-http", daemon=True).start()
    return httpd
