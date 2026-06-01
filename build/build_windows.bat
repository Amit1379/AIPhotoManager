@echo off
setlocal EnableDelayedExpansion
:: ============================================================
:: AI Photo Manager — Windows Build Pipeline
:: ============================================================
:: Produces:  build\AiPhotoManager_Setup.exe
::
:: Requirements (on the build machine):
::   • Python 3.10+ on PATH (for PyInstaller)
::   • The project venv at ..\venv with all dependencies installed
::   • Inno Setup 6 at one of the standard paths below
::
:: Usage:
::   cd build
::   build_windows.bat
:: ============================================================

:: Resolve absolute paths — %~dp0 ends with \, so strip trailing slash for safety
set "SCRIPT_DIR=%~dp0"
if "%SCRIPT_DIR:~-1%"=="\" set "SCRIPT_DIR=%SCRIPT_DIR:~0,-1%"

:: Resolve PROJECT_DIR as the real absolute parent (no ".." left in the string)
for /f "tokens=*" %%i in ("%SCRIPT_DIR%\..") do set "PROJECT_DIR=%%~fi"

set "VENV_PYTHON=%PROJECT_DIR%\venv\Scripts\python.exe"
set "VENV_PYINSTALLER=%PROJECT_DIR%\venv\Scripts\pyinstaller.exe"

echo.
echo ============================================================
echo  AI Photo Manager — Windows Build
echo ============================================================

:: ── Step 0: sanity checks ─────────────────────────────────────
if not exist "%VENV_PYTHON%" (
    echo [ERROR] venv not found at %PROJECT_DIR%\venv
    echo         Run:  python -m venv venv
    echo               venv\Scripts\pip install --extra-index-url https://download.pytorch.org/whl/cpu -r requirements.txt
    echo               venv\Scripts\pip install pyinstaller pillow
    pause & exit /b 1
)

if not exist "%VENV_PYINSTALLER%" (
    echo [INFO] Installing PyInstaller into venv…
    "%VENV_PYTHON%" -m pip install pyinstaller pillow
    if errorlevel 1 ( echo [ERROR] PyInstaller install failed & pause & exit /b 1 )
)

:: ── Step 1: create placeholder icon if missing ────────────────
if not exist "%PROJECT_DIR%\assets\icon.ico" (
    echo [INFO] Generating placeholder icon…
    if not exist "%PROJECT_DIR%\assets" mkdir "%PROJECT_DIR%\assets"
    "%VENV_PYTHON%" "%SCRIPT_DIR%\make_icon.py" 2>&1
)

:: ── Step 2: clean previous dist ──────────────────────────────
if exist "%PROJECT_DIR%\dist" (
    echo [INFO] Cleaning previous dist\…
    rmdir /s /q "%PROJECT_DIR%\dist"
)
if exist "%PROJECT_DIR%\build\launcher" (
    rmdir /s /q "%PROJECT_DIR%\build\launcher"
)

:: ── Step 3: PyInstaller — compile launcher.py ─────────────────
echo.
echo [STEP 1/2] Compiling launcher.exe with PyInstaller…
"%VENV_PYINSTALLER%" ^
    --name launcher ^
    --onedir ^
    --windowed ^
    --icon "%PROJECT_DIR%\assets\icon.ico" ^
    --add-data "%PROJECT_DIR%\requirements.txt;." ^
    --add-data "%PROJECT_DIR%\app.py;." ^
    --add-data "%PROJECT_DIR%\scanner.py;." ^
    --add-data "%PROJECT_DIR%\extractors.py;." ^
    --add-data "%PROJECT_DIR%\semantic.py;." ^
    --add-data "%PROJECT_DIR%\database.py;." ^
    --add-data "%PROJECT_DIR%\config.py;." ^
    --add-data "%PROJECT_DIR%\app_logger.py;." ^
    --add-data "%PROJECT_DIR%\backfill.py;." ^
    --add-data "%PROJECT_DIR%\watcher.py;." ^
    --add-data "%PROJECT_DIR%\security.py;." ^
    --add-data "%PROJECT_DIR%\auth_gate.py;." ^
    --distpath "%PROJECT_DIR%\dist" ^
    --workpath "%PROJECT_DIR%\build\pyinstaller_work" ^
    --specpath "%SCRIPT_DIR%" ^
    --clean ^
    "%PROJECT_DIR%\launcher.py" 2>&1

if errorlevel 1 (
    echo [ERROR] PyInstaller failed.
    pause & exit /b 1
)
echo [OK] launcher.exe compiled → dist\launcher\launcher.exe

:: ── Step 4: Inno Setup ────────────────────────────────────────
echo.
echo [STEP 2/2] Building installer with Inno Setup…

set "ISCC="
for %%P in (
    "C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
    "C:\Program Files\Inno Setup 6\ISCC.exe"
    "C:\InnoSetup6\ISCC.exe"
) do (
    if exist %%P set "ISCC=%%~P"
)

if "%ISCC%"=="" (
    echo [WARN] Inno Setup 6 not found. Skipping installer creation.
    echo        Download from https://jrsoftware.org/isdl.php
    echo        Then run:  "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" build\setup.iss
    goto :skip_inno
)

"%ISCC%" /DPROJECTDIR="%PROJECT_DIR%" "%SCRIPT_DIR%\setup.iss"
if errorlevel 1 (
    echo [ERROR] Inno Setup compilation failed.
    pause & exit /b 1
)
echo [OK] Installer created → build\AiPhotoManager_Setup.exe

:skip_inno

:: ── Step 5: summary ───────────────────────────────────────────
echo.
echo ============================================================
echo  Build complete!
echo ============================================================
if exist "%SCRIPT_DIR%\AiPhotoManager_Setup.exe" (
    echo  Installer : build\AiPhotoManager_Setup.exe
    echo  Distribute this single file to end users.
) else (
    echo  Launcher  : dist\launcher\launcher.exe
    echo  (Install Inno Setup 6 to produce a single-file .exe installer)
)
echo.
pause
