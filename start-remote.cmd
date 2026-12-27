@echo off
setlocal
cd /d "%~dp0"
set "QUANTCANVAS_MASTER_KEY="
if not exist "runtime\quantcanvas-server.exe" (
  echo [QuantCanvas] Run update-native.cmd first. No local build will be attempted.
  pause
  exit /b 1
)
"%~dp0runtime\quantcanvas-server.exe" --standalone --open %*
set "QC_EXIT=%errorlevel%"
if not "%QC_EXIT%"=="0" pause
exit /b %QC_EXIT%
