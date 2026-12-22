DePİk
=====

DePİk, GoodbyeDPI veya başka bir harici araç kullanmadan tamamen kendi Python 3
ve asyncio motoruyla çalışan, koyu temalı bir Windows masaüstü DPI aşma
uygulamasıdır.

Nasıl çalışır?
- 127.0.0.1 üzerinde yerel bir HTTP/HTTPS proxy açar ve tarayıcı isteklerini
  parçalayarak hedef sunuculara iletir (HTTPS'te TLS ClientHello SNI alanını,
  düz HTTP'de Host başlığını böler).
- Yöntem olarak TCP parçalama, TLS kayıt parçalama veya ikisi birden seçilebilir;
  parça boyutu ve parçalar arası gecikme arayüzden ayarlanabilir.
- Alan adlarını DNS over HTTPS (DoH) ile çözer; birincil DoH yanıt vermezse
  otomatik olarak yedek DoH sunucularına ve gerekirse sistem DNS'ine geçer.
- TLS trafiğini çözmez, sertifika kurmaz ve ziyaret kayıtlarını diske yazmaz.
- Uygulama Kontrol ve Günlükler olmak üzere iki sade sekmeden oluşur, sistem
  tepsisine küçültülebilir ve çökme durumunda eski Windows proxy ayarını sonraki
  açılışta otomatik olarak geri yükler.

DePik.exe ile çalıştırma
------------------------
Uygulama doğrudan DePik.exe dosyasına çift tıklanarak çalıştırılabilir; Python
kurulumu veya ek komut gerekmez. Açılan pencerede "DePİkle" butonuna basmanız
yeterlidir.

- İlk açılışta Windows SmartScreen uyarısı çıkarsa "Ek bilgi -> Yine de
  çalıştır" seçeneğiyle devam edebilirsiniz.
- DePik.exe ana dizinde henüz yoksa GitHub'daki Releases bölümünden doğrudan
  indirebilir veya depik\build_exe.bat dosyasına çift tıklayarak ana dizinde
  DePik.exe oluşturabilirsiniz.
