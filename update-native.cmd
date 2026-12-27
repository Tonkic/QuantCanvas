@echo off
setlocal
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File "%~dp0tools\update-native.ps1" %*
set "QC_EXIT=%errorlevel%"
if not "%QC_EXIT%"=="0" pause
exit /b %QC_EXIT%
