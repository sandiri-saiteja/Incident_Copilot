
@echo off

powershell.exe -NoLogo -NoProfile -NonInteractive -ExecutionPolicy RemoteSigned -File "%~dp0start_jarvis.ps1"

exit /b %errorlevel%
