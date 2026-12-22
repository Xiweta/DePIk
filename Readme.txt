DePIk - Windows Kurulum ve Kullanim Kilavuzu
=============================================

DePIk, kendi Python 3 / asyncio DPI asma motoruna sahip, koyu temali
CustomTkinter Windows masaustu uygulamasidir.

Temel Ozellikler:
- GoodbyeDPI veya baska bir harici arac calistirmaz; motor tamamen Python'dadir.
- 127.0.0.1 uzerinde yerel HTTP/HTTPS proxy (CONNECT destekli) olarak calisir.
- TLS ClientHello SNI ve duz HTTP Host basligini boler (TCP, TLS kayit, ikisi).
- Alan adlarini DNS over HTTPS (DoH) ile cozer (varsayilan: Cloudflare DoH).
- TLS trafigini cozmez, sertifika kurmaz, ziyaret kayitlarini diske yazmaz.
- Uygulama coker veya zorla kapatilirsa sonraki acilista eski Windows sistem
  proxy ayari otomatik olarak geri yuklenir.


0. EN KOLAY YOL: KOMUT YAZMADAN HAZIR DePik.exe ALMA
----------------------------------------------------
GitHub'a gonderdiginizde .github/workflows/build-windows-exe.yml dosyasi
Windows uzerinde otomatik olarak testleri calistirir ve tek dosya DePik.exe
uretir. GitHub reponuzda "Releases" (veya "Actions -> Build DePik.exe")
bolumunden DePik.exe dosyasini indirip dogrudan cift tiklayabilirsiniz.

Yerelde Python kuruluysa komut yazmadan depik\build_exe.bat dosyasina cift
tiklamaniz da yeterlidir; sanal ortam, testler ve dist\DePik.exe otomatik
olusturulur.


1. GEREKSINIMLER
----------------
- Windows 10 veya Windows 11
- Python 3.10 veya uzeri (kurulum sirasinda "Add Python to PATH" secili olmali)
- Internet baglantisi (ilk paket kurulumu icin)


2. KURULUM (ADIM ADIM)
----------------------
PowerShell veya Komut Istemi (CMD) acin ve asagidaki komutlari sirayla girin:

1) Proje klasorunu indirip depik dizinine gecin:
   git clone <GITHUB_REPO_ADRESINIZ>
   cd <REPO_KLASORU>\depik

   (ZIP olarak indirdiyseniz arsivi cikarip depik klasorunde PowerShell acin.)

2) Sanal ortam olusturun ve aktif edin:
   python -m venv .venv
   .venv\Scripts\activate

   Not: PowerShell betik izni hatasi verirse once su komutu calistirin:
   Set-ExecutionPolicy -Scope CurrentUser RemoteSigned

3) Gerekli paketleri yukleyin:
   pip install -r requirements.txt


3. TESTLERI CALISTIRMA (ISTEGE BAGLI)
-------------------------------------
Motorun ve kurtarma mantiginin dogru calistigini dogrulamak icin:

   python -m unittest discover -s tests -v

Tum testlerin sonunda "OK" yazmalidir.


4. UYGULAMAYI CALISTIRMA
------------------------
   python main.py

Acilan pencerede:
- "DePIkle" butonuna bastiginizda yerel proxy baslar ve Windows sistem
  proxy ayari otomatik olarak 127.0.0.1:<port> adresine ayarlanir.
- "Baglantiyi test et" butonu testi yerel proxy uzerinden yapar.
- "Durdur" butonuna bastiginizda veya tepsi menusunden "Cikis" yaptiginizda
  eski Windows sistem proxy ayari geri yuklenir.
- Pencere kapatildiginda (ayar aciksa) sistem tepsisine kucultulur ve arka
  planda calismaya devam eder.


5. TEK DOSYA .EXE OLUSTURMA (DePik.exe)
---------------------------------------
Otomatik yol:
   .\build_exe.bat

Manuel yol:
   python -c "from pathlib import Path; from app.tray import save_icon_ico; save_icon_ico(Path('assets/depik.ico'))"
   pyinstaller --noconfirm --clean --onefile --windowed --name DePik --icon assets\depik.ico --collect-all customtkinter --collect-all pystray main.py

Olusan dosya:
   depik\dist\DePik.exe

Bu .exe dosyasini Python kurulu olmayan baska bir Windows bilgisayarda da
dogrudan calistirabilirsiniz.


6. AYAR VE KURTARMA DOSYALARI
-----------------------------
Kullanici ayarlari ve gecici proxy kurtarma yedegi su klasorde saklanir:
   %APPDATA%\DePik\
   - settings.json       (port, yontem, DoH adresi, parca boyutu, gecikme)
   - proxy_backup.json   (yalnizca motor calisirken olusturulur, durunca silinir)

Bu klasore ziyaret edilen siteler veya trafik loglari ASLA yazilmaz.


7. SORUN GIDERME
----------------
- "Port acilamadi": Baska bir uygulama secili portu (varsayilan 8080)
  kullaniyor olabilir. Arayuzden farkli bir port girin (ornegin 8088).
- Cokme sonrasi internet kesilirse: DePik'i bir kez tekrar acin; acilista
  proxy_backup.json algilanir ve eski sistem proxy ayari otomatik geri yuklenir.
  Alternatif olarak Windows Ayarlari -> Ag ve Internet -> Proxy bolumunden
  "Proxy sunucusu kullan" secenegini kapatabilirsiniz.
- Windows SmartScreen uyarisi: Kendi derlediginiz .exe imzasiz oldugu icin
  ilk acilista "Ek bilgi -> Yine de calistir" secenegi gorunebilir.
