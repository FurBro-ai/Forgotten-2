@echo off
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
set PYTHONDONTWRITEBYTECODE=1
set PYTHONHOME=
set PYTHONPATH=
set "NEKTO_PYTHON=py -3.13"
%NEKTO_PYTHON% -c "import sys,struct; assert (3,11) <= sys.version_info[:2] <= (3,14) and struct.calcsize('P') == 8" >nul 2>nul
if not errorlevel 1 goto python_ready
set "NEKTO_PYTHON=py -3.14"
%NEKTO_PYTHON% -c "import sys,struct; assert (3,11) <= sys.version_info[:2] <= (3,14) and struct.calcsize('P') == 8" >nul 2>nul
if not errorlevel 1 goto python_ready
set "NEKTO_PYTHON=python"
%NEKTO_PYTHON% -c "import sys,struct; assert (3,11) <= sys.version_info[:2] <= (3,14) and struct.calcsize('P') == 8" >nul 2>nul
if not errorlevel 1 goto python_ready
echo Install Python 3.13 64-bit: winget install --exact --id Python.Python.3.13
goto fail
:python_ready
if not exist ".venv" goto create_environment
if not exist ".venv\Scripts\python.exe" goto backup_environment
".venv\Scripts\python.exe" -c "import sys,struct,importlib.util,importlib; assert (3,11) <= sys.version_info[:2] <= (3,14) and struct.calcsize('P') == 8; [importlib.import_module(name) for name in ('numpy','nacl','davey','_cffi_backend') if importlib.util.find_spec(name) is not None]" >nul 2>nul
if not errorlevel 1 goto install_packages
:backup_environment
set "NEKTO_VENV_BACKUP=.venv-backup-%RANDOM%-%RANDOM%"
if exist "%NEKTO_VENV_BACKUP%" goto backup_environment
echo Recreating an incompatible Python environment. Existing environment is preserved.
ren ".venv" "%NEKTO_VENV_BACKUP%"
if errorlevel 1 goto fail
:create_environment
%NEKTO_PYTHON% -m venv .venv
if errorlevel 1 goto fail
:install_packages
".venv\Scripts\python.exe" -m pip install --upgrade pip --retries 5 --timeout 60
if errorlevel 1 goto fail
".venv\Scripts\python.exe" -m pip install --only-binary=:all: --retries 5 --timeout 60 -r requirements.txt
if errorlevel 1 goto fail
".venv\Scripts\python.exe" -m pip check
if errorlevel 1 goto fail
".venv\Scripts\python.exe" -c "from pathlib import Path; from browser_ipc import unpacked_extension_dirs; raise SystemExit(not unpacked_extension_dirs(Path('extension')))"
if not errorlevel 1 (
  ".venv\Scripts\python.exe" -m playwright install chromium --no-shell
  if errorlevel 1 goto fail
)
if not exist ".env" (
  >".env" echo DISCORD_TOKEN=PASTE_DISCORD_BOT_TOKEN_HERE
)
".venv\Scripts\python.exe" main.py --prepare-audio
if errorlevel 1 goto fail
".venv\Scripts\python.exe" main.py --install-audio
if errorlevel 1 goto fail
echo Setup complete. Put the bot token in .env, then run start.bat.
pause
exit /b 0
:fail
echo Setup failed. See the error above.
pause
exit /b 1
