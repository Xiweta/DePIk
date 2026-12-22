# DePİk

Kendi Python 3 / `asyncio` DPI aşma motoruna sahip, koyu temalı CustomTkinter Windows masaüstü uygulaması.

- GoodbyeDPI veya herhangi bir harici araç çalıştırmaz.
- TLS trafiğini çözmez, sertifika kurmaz, ziyaret kayıtlarını diske yazmaz.
- Çökme durumunda önceki Windows sistem proxy ayarını sonraki açılışta otomatik geri yükler.

## Klasör Yapısı

```text
depik/
├── main.py                  # Giriş noktası (DePik.exe)
├── requirements.txt         # Bağımlılıklar
├── build_exe.bat            # Windows test + tek .exe derleme betiği
├── README.md
├── engine/                  # Arayüzden bağımsız DPI aşma motoru
│   ├── __init__.py
│   ├── config.py            # Motor ayarları ve doğrulama
│   ├── tls_fragment.py      # ClientHello SNI bulucu, TLS/TCP/HTTP parçalayıcı
│   ├── doh.py               # RFC 8484 DoH çözümleyici (döngüsüz, bellek içi TTL)
│   └── proxy.py             # 127.0.0.1 HTTP/HTTPS (CONNECT) proxy sunucusu
├── app/                     # Windows entegrasyonu ve arayüz katmanı
│   ├── __init__.py
│   ├── settings.py          # Atomik JSON ayar ve proxy yedek deposu
│   ├── windows_proxy.py     # winreg + WinINet sistem proxy ve kurtarma
│   ├── connection_test.py   # Proxy üzerinden bağlantı testi
│   ├── tray.py              # pystray + Pillow sistem tepsisi
│   ├── controller.py        # Thread-safe motor ve arayüz denetleyicisi
│   └── ui.py                # Koyu temalı Türkçe CustomTkinter penceresi
└── tests/
    ├── __init__.py
    ├── test_engine.py       # ClientHello, SNI, DoH ve proxy testleri
    └── test_app_logic.py    # JSON, çökme kurtarma ve bağlantı testi
```

## Kurulum (Windows)

```powershell
cd depik
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

## Testleri Çalıştırma

```powershell
python -m unittest discover -s tests -v
```

## Çalıştırma

```powershell
python main.py
```

## Tek `.exe` Alma (`DePik.exe`)

Hazır betiği çalıştırabilirsin:

```powershell
.\build_exe.bat
```

Veya manuel olarak:

```powershell
python -c "from pathlib import Path; from app.tray import save_icon_ico; save_icon_ico(Path('assets/depik.ico'))"
pyinstaller --noconfirm --clean --onefile --windowed --name DePik --icon assets\depik.ico --collect-all customtkinter --collect-all pystray main.py
```

Çıktı dosyası: `dist\DePik.exe`
