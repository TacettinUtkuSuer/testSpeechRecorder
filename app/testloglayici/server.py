"""FastAPI web sunucusu: tek sayfalık arayüz + REST API + canlı durum akışı (SSE)."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import APP_TITLE, __version__, config, netinfo, paths, profiles, store
from .analysis import models as model_store
from .core import AppError, Core
from .export import csv_writer
from .jsonio import read_json, write_json
from .recorder import sources

log = logging.getLogger(__name__)

WEB_DIR = Path(__file__).resolve().parent / "web"


def open_in_explorer(path: Path) -> None:
    if sys.platform == "win32":
        os.startfile(str(path))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


def create_app(core: Core) -> FastAPI:
    app = FastAPI(title=APP_TITLE, version=__version__, docs_url=None, redoc_url=None, openapi_url=None)

    @app.exception_handler(AppError)
    async def _app_error(_req: Request, exc: AppError):
        return JSONResponse({"error": str(exc)}, status_code=400)

    @app.exception_handler(Exception)
    async def _any_error(_req: Request, exc: Exception):
        log.exception("Beklenmeyen API hatası")
        return JSONResponse({"error": f"Beklenmeyen hata: {exc}"}, status_code=500)

    def _test_dir(test_id: str) -> Path:
        d = store.resolve_test_dir(config.record_dir(), test_id)
        if d is None:
            raise HTTPException(404, "Test bulunamadı")
        return d

    # ------------------------------------------------------------------ durum

    analysis_cache: dict[str, Any] = {"t": 0.0, "v": None}

    def analysis_state() -> dict[str, Any] | None:
        now = time.monotonic()
        if now - analysis_cache["t"] < 1.0:
            return analysis_cache["v"]
        cur = core.analysis.current()
        v = None
        if cur:
            d = config.record_dir() / cur
            t = store.load_test(d) or {}
            v = {"test_id": cur, "name": t.get("name"), **(core.analysis.progress(d) or {})}
        analysis_cache.update(t=now, v=v)
        return v

    def full_state() -> dict[str, Any]:
        return {
            "version": __version__,
            "server_time": time.time(),
            "recording": core.recording_status(),
            "analysis": analysis_state(),
            "download": core.downloads.status(),
            "enrolling": core.enrolling,
            "last_test_id": core.last_test_id,
        }

    @app.get("/api/ping")
    def ping():
        return {"ok": True, "app": "TestLoglayici", "version": __version__}

    @app.get("/api/state")
    def state():
        return full_state()

    @app.get("/api/events")
    async def events(request: Request):
        async def gen():
            yield "retry: 2000\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    data = json.dumps(full_state(), ensure_ascii=False)
                except Exception as exc:  # durum okunamazsa akışı kesme
                    data = json.dumps({"error": str(exc)})
                yield f"data: {data}\n\n"
                await asyncio.sleep(0.1 if core.recording else 0.5)

        return StreamingResponse(gen(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.get("/api/info")
    def info():
        cfg = config.load()
        port = cfg.get("port")
        ips = netinfo.lan_ips()
        urls = [f"http://{ip}:{port}" for ip in ips]
        return {
            "version": __version__,
            "record_dir": str(config.record_dir(cfg)),
            "urls": urls,
            "qr": netinfo.qr_svg(urls[0]) if urls else "",
            "models": model_store.status(),
            "model_choices": config.MODEL_CHOICES,
            "hardware": read_json(paths.data_dir() / "hardware.json", default={}) or {},
        }

    # ------------------------------------------------------------------ ayarlar

    @app.get("/api/config")
    def get_config():
        cfg = config.load()
        cfg["record_dir"] = str(config.record_dir(cfg))
        cfg["glossary_prompt"] = config.glossary_prompt(cfg.get("glossary") or [])
        return cfg

    @app.put("/api/config")
    def put_config(body: dict = Body(...)):
        allowed = {"model", "glossary", "diarization_threshold", "record_dir", "device", "open_browser_on_start"}
        changes = {k: v for k, v in body.items() if k in allowed}
        if "model" in changes and changes["model"] not in config.MODEL_CHOICES:
            raise AppError("Geçersiz model seçimi")
        if "glossary" in changes:
            g = changes["glossary"]
            if isinstance(g, str):
                g = [x.strip() for x in g.replace("\n", ",").split(",")]
            changes["glossary"] = [x for x in (str(y).strip() for y in g) if x][:300]
        if "diarization_threshold" in changes:
            changes["diarization_threshold"] = min(0.85, max(0.25, float(changes["diarization_threshold"])))
        if "record_dir" in changes:
            if core.recording:
                raise AppError("Kayıt sürerken kayıt klasörü değiştirilemez.")
            p = Path(str(changes["record_dir"]).strip())
            if not p.is_absolute():
                raise AppError("Kayıt klasörü tam yol olmalıdır (ör. C:\\Test_Kayitlari).")
            try:
                p.mkdir(parents=True, exist_ok=True)
                probe = p / ".yazma_testi"
                probe.write_text("ok")
                probe.unlink()
            except OSError as exc:
                raise AppError(f"Klasöre yazılamıyor: {exc}") from exc
            changes["record_dir"] = str(p)
        return config.update(**changes)

    # ------------------------------------------------------------------ cihazlar / modeller

    @app.get("/api/devices")
    def devices():
        if not core.recording and not core.enrolling:
            sources.reinit_portaudio()  # yeni takılan USB mikrofonları görmek için
        return {"devices": sources.list_devices(), "default_label": sources.DEFAULT_DEVICE_LABEL,
                "selected": config.load().get("device")}

    @app.get("/api/models")
    def models_status():
        return {"status": model_store.status(), "choices": config.MODEL_CHOICES,
                "download": core.downloads.status()}

    @app.post("/api/models/{name}/download")
    def download_model(name: str):
        if name not in config.MODEL_CHOICES:
            raise AppError("Bilinmeyen model")
        try:
            core.downloads.start(name)
        except RuntimeError as exc:
            raise AppError(str(exc)) from exc
        return {"ok": True}

    # ------------------------------------------------------------------ kayıt

    @app.post("/api/recording/start")
    def rec_start(body: dict = Body(...)):
        n = body.get("num_speakers")
        try:
            n = int(n) if n not in (None, "", 0, "0") else None
        except (TypeError, ValueError):
            n = None
        return core.start_recording(body.get("name", ""), body.get("device"), body.get("model"), n)

    @app.post("/api/recording/stop")
    def rec_stop():
        return core.stop_recording()

    @app.post("/api/recording/bookmark")
    def rec_bookmark(body: dict = Body(default={})):
        return core.bookmark((body or {}).get("note", ""))

    # ------------------------------------------------------------------ testler

    def _summary(t: dict[str, Any], d: Path) -> dict[str, Any]:
        a = read_json(d / store.ANALYSIS_FILE, default=None) if t.get("status") == store.STATUS_DONE else None
        speakers = [{"id": s["id"], "name": s.get("name"), "color": s.get("color")} for s in (a or {}).get("speakers", [])]
        return {
            "id": t["id"], "name": t.get("name"), "start_wall": t.get("start_wall"),
            "duration": store.test_duration(t), "status": t.get("status"), "error": t.get("error"),
            "bookmarks": len(t.get("bookmarks", [])), "speakers": speakers,
            "segments": len((a or {}).get("segments", [])), "crash_recovered": t.get("crash_recovered", False),
            "has_audio": store.audio_file(d) is not None, "model": t.get("model"),
        }

    @app.get("/api/tests")
    def tests():
        root = config.record_dir()
        out = []
        for t in store.list_tests(root):
            try:
                out.append(_summary(t, root / t["id"]))
            except Exception:
                log.exception("Test özeti okunamadı: %s", t.get("id"))
        return {"tests": out, "record_dir": str(root)}

    @app.get("/api/tests/{test_id}")
    def test_detail(test_id: str):
        d = _test_dir(test_id)
        t = store.load_test(d) or {}
        a = read_json(d / store.ANALYSIS_FILE, default=None)
        if a:
            for s in a.get("speakers", []):
                s.pop("centroid", None)
        af = store.audio_file(d)
        return {
            "test": t, "summary": _summary(t, d), "analysis": a,
            "progress": core.analysis.progress(d) if t.get("status") in (store.STATUS_ANALYZING, store.STATUS_ERROR) else None,
            "audio_url": f"/api/tests/{test_id}/audio" if af else None,
            "folder": str(d),
        }

    @app.get("/api/tests/{test_id}/audio")
    def test_audio(test_id: str):
        d = _test_dir(test_id)
        af = store.audio_file(d)
        if af is None:
            raise HTTPException(404, "Ses dosyası henüz hazır değil")
        media = "audio/ogg" if af.suffix == ".ogg" else "audio/mpeg"
        return FileResponse(af, media_type=media)  # HTTP Range desteklidir (saniyeye atlama)

    @app.put("/api/tests/{test_id}/speakers")
    def rename_speakers(test_id: str, body: dict = Body(...)):
        d = _test_dir(test_id)
        t = store.load_test(d) or {}
        if t.get("status") == store.STATUS_ANALYZING:
            raise AppError("Analiz sürerken isimler değiştirilemez.")
        a = read_json(d / store.ANALYSIS_FILE, default=None)
        if not a:
            raise AppError("Bu testin analizi henüz yok.")
        changes = body.get("speakers") or {}
        saved = []
        for s in a.get("speakers", []):
            ch = changes.get(s["id"])
            if ch is None:
                continue
            name = str(ch.get("name") or "").strip()[:60]
            s["name"] = name or None
            s["auto_named"] = False
            if name and ch.get("save_profile") and s.get("centroid"):
                profiles.add(name, s["centroid"], weight=1)
                saved.append(name)
        try:
            a["csv_files"] = csv_writer.export(d, a, t.get("bookmarks"))
        except csv_writer.CsvLockedError as exc:
            raise AppError(str(exc)) from exc
        write_json(d / store.ANALYSIS_FILE, a, backup=True)
        return {"ok": True, "csv_files": a["csv_files"], "profiles_saved": saved}

    @app.post("/api/tests/{test_id}/reanalyze")
    def reanalyze(test_id: str, body: dict = Body(default={})):
        d = _test_dir(test_id)
        t = store.load_test(d) or {}
        if t.get("status") in (store.STATUS_RECORDING, store.STATUS_ANALYZING):
            raise AppError("Bu test şu anda kayıtta veya analizde.")
        model = (body or {}).get("model")
        if model in config.MODEL_CHOICES:
            t["model"] = model
        n = (body or {}).get("num_speakers")
        if n is not None:
            try:
                t["num_speakers"] = int(n) if int(n) > 0 else None
            except (TypeError, ValueError):
                pass
        store.save_test(d, t)
        core.analysis.enqueue(d)
        return {"ok": True}

    @app.post("/api/tests/{test_id}/open-folder")
    def open_folder(test_id: str):
        open_in_explorer(_test_dir(test_id))
        return {"ok": True}

    @app.post("/api/open-record-dir")
    def open_record_dir():
        open_in_explorer(config.record_dir())
        return {"ok": True}

    # ------------------------------------------------------------------ ses profilleri

    @app.get("/api/profiles")
    def get_profiles():
        return {"profiles": profiles.list_profiles()}

    @app.post("/api/profiles/enroll")
    def enroll(body: dict = Body(...)):
        from .jobs import enroll_voice

        name = str(body.get("name") or "").strip()[:60]
        if not name:
            raise AppError("İsim girin.")
        wav = core.record_enrollment(body.get("device") or config.load().get("device"), seconds=5.0)
        try:
            vec = enroll_voice(wav)
        except RuntimeError as exc:
            raise AppError(str(exc)) from exc
        profiles.add(name, vec, weight=2)
        return {"ok": True, "profiles": profiles.list_profiles()}

    @app.delete("/api/profiles/{name}")
    def delete_profile(name: str):
        profiles.delete(name)
        return {"profiles": profiles.list_profiles()}

    # ------------------------------------------------------------------ arayüz

    @app.get("/", response_class=HTMLResponse)
    def index():
        html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
        return HTMLResponse(html.replace("{{VERSION}}", __version__),
                            headers={"Cache-Control": "no-cache"})

    app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")
    return app
