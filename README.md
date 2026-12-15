# Test Loglayıcı

Mühendislik test sahaları için **eller serbest ses ve olay loglama sistemi**. Testler sırasında
mühendislerin konuşmalarını saatlerce kesintisiz kaydeder. Test bitince konuşmaları **tamamen
yerel yapay zeka** ile metne döker, konuşmacıları ayırır ve zaman damgalı Excel/CSV notları üretir.
Hesap, API anahtarı, token veya lisans onayı gerekmez.

- Kullanıcı kılavuzu: [docs/KURULUM.md](docs/KURULUM.md)
- Sürüm: [`VERSION`](VERSION) (arayüzde, kurulum dosyası adında ve GitHub Release etiketinde aynıdır)

## Mimari

```
Tarayıcı (localhost:PORT veya ağdan IP:PORT)
   │  HTML/CSS/JS arayüz + SSE canlı durum
   ▼
Ana süreç (pythonw, sistem tepsisi) ── FastAPI/uvicorn, kayıt motoru, analiz kuyruğu
   │   • YAPAY ZEKA KÜTÜPHANESİ YÜKLEMEZ → kayıt boyunca ~55-60 MB sabit bellek
   │   • mikrofon → 16 kHz mono → 15 dk'lık WAV parçaları (fsync + çökme onarımı)
   │   • watchdog (USB kopma), uyku engeli, disk izleme, Ctrl+Alt+B kısayolu
   ▼
Analiz alt süreci (düşük öncelik) ── iş bitince kapanır → bellek %100 geri döner
       Silero VAD → faster-whisper (GPU float16 / CPU int8) → Sherpa-ONNX WeSpeaker
       → global kümeleme → profil eşleştirme → CSV → FFmpeg Opus → ham parçaları sil
```

| Bileşen | Teknoloji |
|---|---|
| Konuşma algılama | Silero VAD (faster-whisper içinde gömülü ONNX) |
| Metne dönüştürme | faster-whisper / CTranslate2 (`small`, `medium`, `large-v3-turbo`), dil `tr` |
| Konuşmacı ayrıştırma | Sherpa-ONNX + WeSpeaker ResNet34 + iki aşamalı hiyerarşik kümeleme |
| Ses sıkıştırma | imageio-ffmpeg (gömülü FFmpeg), Opus 24 kbps |
| Kurulum | Inno Setup + gömülü Python 3.12 + `uv` (kilitli, hash doğrulamalı bağımlılıklar) |

PyTorch kullanılmaz. Bu sayede kurulum CPU'da ~400 MB, GPU'da ~2.5 GB indirir.

## Dosya ağacı

```
VERSION                         tek sürüm kaynağı
app/
  launcher.pyw                  başlatıcı (stdlib): ilk kurulum ekranı, tek örnek, uygulamayı başlatma
  requirements/                 cpu.in, gpu.in -> lock-cpu.txt, lock-gpu.txt (Windows, hash'li)
  testloglayici/
    __main__.py                 ana süreç: uvicorn + tray + Windows olayları
    bootstrap.py                ilk kurulum adımları (uv venv, uv pip sync, model indirme)
    config.py paths.py ...      ayarlar, dizinler, atomik JSON, log yönlendirme
    core.py jobs.py server.py   kayıt kontrolü, analiz kuyruğu, REST API + SSE
    recorder/                   ses kaynağı, oturum (parçalama/watchdog), WAV, kurtarma, uyku engeli
    analysis/                   worker (alt süreç), asr, diarize, compress, models
    export/csv_writer.py        Excel uyumlu CSV (utf-8-sig, ;)
    web/                        index.html, app.js, style.css, setup.html
installer/TestLoglayici.iss     Inno Setup betiği (port sorusu, güvenlik duvarı, veri koruma)
.github/workflows/release.yml   VERSION değişince: test → paketle → .exe → GitHub Release
tests/                          birim testleri, 10 saatlik dayanıklılık testi, uçtan uca boru hattı
```

## Geliştirme

```bash
uv venv .venv --python 3.12
```

```bash
uv pip install --python .venv/bin/python -r app/requirements/cpu.in pytest
```

Testler (mikrofon gerekmez, sahte ses kaynağı kullanılır):

```bash
.venv/bin/python -m pytest -q tests
```

10 saatlik kayıt simülasyonu (bellek sabit mi, parçalar eksiksiz mi):

```bash
SOAK_HOURS=10 .venv/bin/python -m pytest -s tests/test_recorder_soak.py::test_long_recording_memory_flat
```

Uygulamayı mikrofonsuz çalıştırma (sahte ses + sahte ASR):

```bash
cd app && TESTLOGLAYICI_FAKE_AUDIO=1 TESTLOGLAYICI_FAKE_ASR=1 ../.venv/bin/python -m testloglayici
```

Bağımlılık kilit dosyalarını güncelleme:

```bash
cd app/requirements && uv pip compile cpu.in -o lock-cpu.txt --python-version 3.12 --python-platform x86_64-pc-windows-msvc --generate-hashes --no-header && uv pip compile gpu.in -o lock-gpu.txt --python-version 3.12 --python-platform x86_64-pc-windows-msvc --generate-hashes --no-header
```

Kilit dosyası değişince kullanıcıların ortamı bir sonraki açılışta otomatik güncellenir (yalnızca farklar iner).

## Sürüm yayınlama

Tüm geliştirme `main` dalındadır. Yeni sürüm için iki yol vardır:

1. `VERSION` dosyasını artırıp (`1.0.0` → `1.0.1`) `main`'e gönderin, **veya**
2. GitHub → Actions → **Derle ve Yayınla** → *Run workflow* → `patch`/`minor`/`major` seçin.
   İş akışı `VERSION`'ı kendisi artırır ve `[skip ci]` ile commit eder.

İş akışı testleri çalıştırır, gömülü Python ve `uv.exe`'yi paketler,
`TestLoglayici_Setup_v<VERSION>.exe` dosyasını üretir, commit geçmişinden sürüm notları
yazar ve `v<VERSION>` etiketiyle GitHub Release yayınlar.
