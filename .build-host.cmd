@echo off
setlocal
cd /d "%~dp0"
set "PY=%~dp0.build\runtime\Scripts\python.exe"
if not exist "%PY%" (
  echo Missing project-local Python environment. Read README.md for installation.
  exit /b 2
)
if not defined LANLOOM_DELIVERY set "LANLOOM_DELIVERY=deliver"
if not exist "%~dp0%LANLOOM_DELIVERY%\Lanloom Flow Android.apk" (
  echo Missing Android APK - build mesh, the UI and the Android controller first. See README.md.
  exit /b 3
)
"%PY%" -m pip install --disable-pip-version-check "pythonnet>=3.0.5" "pywin32>=306" "qrcode>=8.3" "cryptography>=46" || exit /b 1
"%PY%" -m PyInstaller --noconfirm --clean "Lanloom Flow.spec"
if errorlevel 1 exit /b %errorlevel%
if not exist "%~dp0%LANLOOM_DELIVERY%" mkdir "%~dp0%LANLOOM_DELIVERY%"
copy /Y "%~dp0dist\Lanloom Flow.exe" "%~dp0%LANLOOM_DELIVERY%\Lanloom Flow.exe" >nul || exit /b 1
certutil -hashfile "%~dp0%LANLOOM_DELIVERY%\Lanloom Flow.exe" SHA256 || exit /b 1
if defined CI exit /b 0
"%PY%" create_shortcut.py --delivery "%LANLOOM_DELIVERY%"
exit /b %errorlevel%
