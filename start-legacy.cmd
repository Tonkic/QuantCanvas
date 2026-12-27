@echo off
setlocal
cd /d "%~dp0"
where uv >nul 2>nul
if not errorlevel 1 (
  set "UV_CMD=uv"
) else if exist "%LOCALAPPDATA%\Programs\Python\Python312\Scripts\uv.exe" (
  set "UV_CMD=%LOCALAPPDATA%\Programs\Python\Python312\Scripts\uv.exe"
) else (
    echo [QuantCanvas] uv was not found. Install it from https://docs.astral.sh/uv/
    pause
    exit /b 1
)
if not exist ".venv\Scripts\quantcanvas-dev.exe" (
  echo [QuantCanvas] Preparing Python environment...
  "%UV_CMD%" sync
  if errorlevel 1 (
    pause
    exit /b 1
  )
)
"%UV_CMD%" run quantcanvas-dev %*
set "QC_EXIT=%errorlevel%"
if not "%QC_EXIT%"=="0" pause
exit /b %QC_EXIT%
