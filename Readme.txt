DePİk
=====

DPI Nedir?
----------
DPI (Derin Paket İnceleme / Deep Packet Inspection), ağ üzerinden geçen
paketlerin başlık ve içerik bilgilerini inceleyerek belirli bağlantıların
tespit edilmesini veya kısıtlanmasını sağlayan ağ filtreleme yöntemidir.

DePİk Ne İşe Yarar?
-------------------
DePİk, kendi yerel HTTP/HTTPS proxy motoruyla bağlantıları küçük parçalara
bölerek (HTTPS'te TLS ClientHello SNI alanını, düz HTTP'de Host başlığını
parçalayarak) ve alan adlarını DNS over HTTPS (DoH) üzerinden çözerek bu
incelemeye takılmadan bağlantı kurulmasına yardımcı olan koyu temalı bir
Windows masaüstü uygulamasıdır.

- TLS trafiğini çözmez, sertifika kurmaz ve ziyaret kayıtlarını diske yazmaz.
- Kontrol ve Günlükler olmak üzere iki sade sekmeden oluşur, sistem tepsisine
  küçültülebilir ve beklenmedik kapanışta eski Windows proxy ayarını sonraki
  açılışta otomatik geri yükler.

Kullanım Kılavuzu
-----------------
1. Kurulum (Setup):
   Ana dizindeki "setup.pyw" dosyasını çalıştırın ve açılan kurulum ekranında
   "Kurulumu Başlat" butonuna tıklayın. Sihirbaz gerekli bileşenleri arka
   planda hazırlar, testleri doğrular ve ana dizinde "DePik.exe" dosyasını
   oluşturur.

2. Çalıştırma (DePik.exe):
   Kurulum tamamlandığında "DePİk'i Başlat" butonuna basabilir veya doğrudan
   ana dizindeki "DePik.exe" dosyasına çift tıklayabilirsiniz. Açılan
   pencerede "DePİkle" butonuna basarak kullanmaya başlayabilirsiniz.
