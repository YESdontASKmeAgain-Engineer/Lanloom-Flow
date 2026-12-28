@echo off
setlocal
cd /d "%~dp0"
set "PY=.build\runtime\Scripts\python.exe"
if not exist "%PY%" (
  echo Missing project-local Python runtime. Read README.md for setup.
  exit /b 2
)
"%PY%" create_shortcut.py
exit /b %errorlevel%
