@echo off
setlocal
chcp 65001 >nul 2>&1
set "PS=powershell.exe"
where pwsh.exe >nul 2>&1 && set "PS=pwsh.exe"
"%PS%" -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0Update-FreeProxies.ps1" %*
echo.
pause
endlocal
