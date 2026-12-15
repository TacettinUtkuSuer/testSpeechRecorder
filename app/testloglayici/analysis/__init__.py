"""Analiz katmanı: AYRI BİR ALT SÜREÇTE çalışır (worker.py).

Analiz bitince süreç kapanır; CTranslate2/ONNX'in ayırdığı tüm bellek işletim
sistemine %100 geri döner. Ana (kayıt + web) süreç hiçbir zaman bu modülleri
import etmez (models.py'nin hafif durum fonksiyonları hariç).
"""
