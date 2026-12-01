@echo off
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
set PYTHONDONTWRITEBYTECODE=1
set PYTHONHOME=
set PYTHONPATH=
if "%~1"=="--manual-browser" if "%~2"=="" (
  ".venv\Scripts\python.exe" main.py --manual-browser
  exit /b
)
if not exist ".venv\Scripts\python.exe" (
  call setup.bat
  if errorlevel 1 exit /b 1
)
".venv\Scripts\python.exe" -c "import sys,struct; assert (3,11) <= sys.version_info[:2] <= (3,14) and struct.calcsize('P') == 8; import main, sounddevice; from playwright.async_api import async_playwright; from importlib.metadata import version; assert version('discord-ext-voice-recv') == '0.5.2a179'; assert version('discord.py') == '2.7.1'; assert version('davey') == '0.1.6'" >nul 2>nul
if errorlevel 1 (
  call setup.bat
  if errorlevel 1 exit /b 1
)
".venv\Scripts\python.exe" main.py %*
pause
