# Test Loglayıcı — Kurulum ve Kullanım Kılavuzu

## 1. Kurulum

1. GitHub **Releases** sayfasından `TestLoglayici_Setup_v<SÜRÜM>.exe` dosyasını indirin.
2. Dosyayı çalıştırın.
   - **Windows SmartScreen uyarısı** ("Windows bilgisayarınızı korudu") çıkarsa:
     **Ek bilgi → Yine de çalıştır** seçin. Kurulum dosyası kurum içi dağıtıldığı için
     dijital olarak imzalanmamıştır; bu uyarı normaldir.
3. Sihirbazda:
   - **Port numarası**: varsayılan `8765`. Bu port başka bir programla çakışıyorsa değiştirin.
   - **USB seçici askıya almayı kapat** (önerilir): uzun kayıtlarda Windows'un USB mikrofonu
     güç tasarrufu için kapatmasını engeller.
   - **Windows açılınca başlat** (isteğe bağlı): uygulama sistem tepsisinde hazır bekler.
4. Kurulum bitince uygulama açılır.

### İlk açılış (tek seferlik)

İlk açılışta tarayıcıda **İlk Kurulum** ekranı görünür. Uygulama:

1. Donanımı tarar (NVIDIA GPU varsa hızlandırma için CUDA paketleri seçilir).
2. `%LOCALAPPDATA%\TestLoglayici\venv` içine izole bir Python ortamı kurar.
3. Kütüphaneleri indirir (CPU: ~400 MB, GPU: ~2.5 GB).
4. Yapay zeka modellerini indirir (konuşma tanıma ~0.5–1.6 GB + konuşmacı modeli ~26 MB).

Bu işlemden sonra uygulama **tamamen çevrimdışı** çalışır. Hesap, API anahtarı veya lisans onayı gerekmez.

### Kurumsal ağ / güvenlik duvarı

İlk kurulum aşağıdaki adreslere HTTPS (443) erişimi gerektirir. Engel varsa kurulum ekranı
bunu açıkça belirtir; BT ekibinizden izin isteyip **Tekrar Dene**'ye basın (inmiş dosyalar tekrar inmez).

| Adres | Amaç |
|---|---|
| `pypi.org`, `files.pythonhosted.org` | Python kütüphaneleri |
| `huggingface.co`, `*.hf.co` | Konuşma tanıma (Whisper) modelleri |
| `github.com`, `objects.githubusercontent.com`, `release-assets.githubusercontent.com` | Konuşmacı ayrıştırma modeli |

- Kurumsal proxy kullanılıyorsa `HTTPS_PROXY` ortam değişkeni tanımlı olmalıdır.
- SSL denetimi yapan kurumsal ağlarda Windows sertifika deposu otomatik kullanılır.
- Model indirilemezse **Modelleri Sonra İndir** ile devam edilebilir; model ilk analizde tekrar denenir.

## 2. Kullanım

### Kayıt
1. **Test Adı** girin (örn. `Pompa_Basinc_Testi`), mikrofonu ve analiz modelini seçin.
2. **BAŞLAT**'a basın. Büyük kronometre, gerçek saat ve ses seviyesi göstergesi görünür.
3. Önemli anlarda **İşaretçi** bırakın:
   - Arayüzdeyken **Space** tuşu,
   - Tarayıcı arka plandayken bile **Ctrl+Alt+B** (global kısayol, onay sesi verir).
4. **DURDUR**'a basın. Analiz arka planda otomatik başlar.

Kayıt sırasında:
- Ses diske 15 dakikalık parçalar halinde yazılır. Elektrik kesilirse en fazla birkaç saniye kaybolur;
  uygulama yeniden açılınca kayıt otomatik kurtarılır ve analiz edilir.
- USB mikrofon koparsa uygulama otomatik yeniden bağlanır. Kopma süresi zaman ekseninde boşluk olarak işlenir.
- Bilgisayarın uyku moduna geçmesi engellenir. **Not:** Dizüstü bilgisayarın kapağını kapatmak, Windows
  güç ayarına göre uykuya geçirebilir; uzun testlerde kapağı açık bırakın veya
  *Güç Seçenekleri → Kapağı kapatınca: Hiçbir şey yapma* ayarını kullanın.
- Tarayıcıyı kapatmak kaydı durdurmaz. Kayıt, sistem tepsisindeki uygulamada sürer.

### Tablet / telefondan izleme
Üst menüdeki **📱 Ağ** düğmesi, aynı ağdaki cihazlardan bağlanılacak adresi ve QR kodunu gösterir.

### Analiz ve inceleme
- İlerleme çubuğu, kalan tahmini süre ve kullanılan donanım (GPU/CPU) gösterilir.
- Analiz bitince her konuşmacı için **▶ 3 sn Örnek Dinle** ile kişiyi dinleyip ismini yazın ve
  **İsimleri Kaydet**'e basın. Tüm CSV dosyaları anında güncellenir.
- Aynı kişi iki konuşmacıya bölünmüşse ikisine de aynı ismi verin; satırlar birleştirilir.
- **Ses profili olarak kaydet** seçilirse kişi sonraki testlerde otomatik tanınır.
- Satıra veya zaman çizelgesine tıklamak sesi o andan oynatır.

### Ses profilleri (isteğe bağlı)
**Ses Profilleri** sekmesinde kişi 5 saniye konuşarak profil oluşturur.

## 3. Çıktı dosyaları

`C:\Test_Kayitlari\2026-12-15_13-58_Pompa_Basinc_Testi\`

| Dosya | İçerik |
|---|---|
| `ses_kaydi.ogg` | Sıkıştırılmış birleşik ses (Opus, ~11 MB/saat) |
| `tum_konusmalar.csv` | `Saat ; Gecen_Sure ; Konusmaci ; Metin` (işaretçiler dahil) |
| `<Konusmaci_Adi>.csv` | Her kişinin yalnızca kendi satırları |
| `test.json`, `analiz.json` | Uygulamanın kullandığı ayrıntılı veriler |

CSV dosyaları Excel'de çift tıklayınca Türkçe karakterler bozulmadan açılır (UTF-8 BOM, `;` ayırıcı).
Excel'de açıkken isim değiştirirseniz uygulama dosyayı kapatmanızı ister.

## 4. Güncelleme ve veri koruma

Yeni sürümün kurulum dosyasını çalıştırmanız yeterlidir. Yalnızca program kodları
(`C:\Program Files\TestLoglayici`) güncellenir. Şunlar **asla silinmez**:

- Test kayıtları: `C:\Test_Kayitlari`
- Ayarlar, Python ortamı, modeller, ses profilleri, loglar: `%LOCALAPPDATA%\TestLoglayici`

Uygulama açıkken kurulum sizi önce uygulamayı kapatmanız için uyarır (sistem tepsisi → Çıkış).

## 5. Sorun giderme

| Durum | Çözüm |
|---|---|
| Arayüz açılmıyor | Tarayıcıda `http://localhost:8765` adresine gidin (port farklıysa onu yazın). |
| "Port kullanımda" uyarısı | Kurulumu tekrar çalıştırıp farklı port seçin. |
| USB mikrofon sık kopuyor | Kurulumdaki "USB seçici askıya almayı kapat" seçeneğini işaretleyin; farklı USB portu deneyin. |
| "Mikrofondan ses gelmiyor" uyarısı | Mikrofonun sessize alınmadığını ve Windows gizlilik ayarlarında mikrofon iznini kontrol edin. |
| Aynı kişi birkaç konuşmacıya bölünüyor | Aynı ismi verin veya Ayarlar → hassasiyeti sağa kaydırıp **Yeniden Analiz** yapın. |
| Farklı kişiler tek konuşmacı oluyor | Hassasiyeti sola kaydırın veya başlatırken konuşmacı sayısını girin. |

Loglar: `%LOCALAPPDATA%\TestLoglayici\logs\` (`app.log`, `analysis.log`, `launcher.log`).
