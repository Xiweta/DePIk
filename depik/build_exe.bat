@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

set "NO_PAUSE=0"
if /I "%~1"=="--no-pause" set "NO_PAUSE=1"

if not exist ".venv\Scripts\python.exe" (
    echo [0/4] Sanal ortam olusturuluyor...
    python -m venv .venv
    if errorlevel 1 exit /b 1
)

echo [1/4] Bagimliliklar yukleniyor...
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\pip.exe install -r requirements.txt
if errorlevel 1 exit /b 1

echo [2/4] Motor ve uygulama testleri calistiriliyor...
.venv\Scripts\python.exe -m unittest discover -s tests -v
if errorlevel 1 exit /b 1

echo [3/4] Uygulama simgesi olusturuluyor...
.venv\Scripts\python.exe -c "from pathlib import Path; from app.tray import save_icon_ico; save_icon_ico(Path('assets/depik.ico'))"
if errorlevel 1 exit /b 1

echo [4/4] Tek dosya DePik.exe olusturuluyor...
.venv\Scripts\pyinstaller.exe --noconfirm --clean --onefile --windowed ^
  --name DePik ^
  --icon assets\depik.ico ^
  --add-data "assets;assets" ^
  --collect-all customtkinter ^
  --collect-all pystray ^
  --collect-all certifi ^
  main.py
if errorlevel 1 exit /b 1

copy /y "dist\DePik.exe" "..\DePik.exe" >nul
if errorlevel 1 exit /b 1

echo [TAMAM] DePik.exe ana dizine olusturuldu.
if "%NO_PAUSE%"=="0" pause
endlocal
