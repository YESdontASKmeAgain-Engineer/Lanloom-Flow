@echo off
setlocal
cd /d "%~dp0"
set "PY=%~dp0.build\runtime\Scripts\python.exe"
if not exist "%PY%" (
  echo Missing project-local Python environment. Read README.md for installation.
  exit /b 2
)
if not exist "%~dp0deliver\Lanloom Flow Android.apk" (
  echo Missing deliver\Lanloom Flow Android.apk - build the Android controller first: "%PY%" android\build_apk.py
  exit /b 3
)
"%PY%" -m pip install --disable-pip-version-check "pythonnet>=3.0.5" "pywin32>=306" "qrcode>=8.3" || exit /b 1
"%PY%" -m PyInstaller --noconfirm --clean "Lanloom Flow.spec"
if errorlevel 1 exit /b %errorlevel%
if not exist "%~dp0deliver" mkdir "%~dp0deliver"
copy /Y "%~dp0dist\Lanloom Flow.exe" "%~dp0deliver\Lanloom Flow.exe" >nul
certutil -hashfile "%~dp0deliver\Lanloom Flow.exe" SHA256
