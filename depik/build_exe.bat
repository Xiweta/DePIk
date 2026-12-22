@echo off
setlocal
cd /d "%~dp0"

echo [1/4] Bagimliliklar yukleniyor...
pip install -r requirements.txt
if errorlevel 1 exit /b 1

echo [2/4] Motor ve uygulama testleri calistiriliyor...
python -m unittest discover -s tests -v
if errorlevel 1 exit /b 1

echo [3/4] Uygulama simgesi olusturuluyor...
python -c "from pathlib import Path; from app.tray import save_icon_ico; save_icon_ico(Path('assets/depik.ico'))"
if errorlevel 1 exit /b 1

echo [4/4] Tek dosya DePik.exe olusturuluyor...
pyinstaller --noconfirm --clean --onefile --windowed ^
  --name DePik ^
  --icon assets\depik.ico ^
  --collect-all customtkinter ^
  --collect-all pystray ^
  main.py
if errorlevel 1 exit /b 1

echo.
echo Tamamlandi! Cikti dosyasi: dist\DePik.exe
endlocal
