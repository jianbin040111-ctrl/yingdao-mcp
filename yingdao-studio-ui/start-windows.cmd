@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
set PYTHONUTF8=1
set PYTHONDONTWRITEBYTECODE=1
if not exist ".venv\Scripts\python.exe" (
  where py >nul 2>nul
  if not errorlevel 1 (
    py -3.12 -m venv .venv
  ) else (
    where uv >nul 2>nul
    if errorlevel 1 goto failed
    uv venv --python 3.12 .venv
  )
  if errorlevel 1 goto failed
)
if not exist ".venv\.studio-ready" (
  where uv >nul 2>nul
  if not errorlevel 1 (
    uv pip install --python ".venv\Scripts\python.exe" -r requirements.txt
  ) else (
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
  )
  if errorlevel 1 goto failed
  echo ok > ".venv\.studio-ready"
)
".venv\Scripts\python.exe" -B selftest.py
if errorlevel 1 goto failed
".venv\Scripts\python.exe" -B preview.py
if errorlevel 1 goto failed
pause
exit /b 0
:failed
echo Setup failed. Install Python 3.12 x64 (with py launcher or uv) and retry.
pause
exit /b 1
