@echo off
setlocal
cd /d "%~dp0"
set "QUANTCANVAS_MASTER_KEY="
if not exist "runtime\quantcanvas-desktop.exe" (
  echo [QuantCanvas] Run update-native.cmd first. No local build will be attempted.
  pause
  exit /b 1
)
"%~dp0runtime\quantcanvas-desktop.exe" %*
exit /b %errorlevel%
