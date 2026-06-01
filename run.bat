@echo off
title AI Photo Manager
echo Starting AI Photo Manager...
echo.

echo [1] Checking venv...
if not exist "venv\Scripts\python.exe" (
    echo ERROR: venv not found. Run setup first:
    echo   python -m venv venv
    echo   venv\Scripts\pip install --extra-index-url https://download.pytorch.org/whl/cpu -r requirements.txt
    pause
    exit /b 1
)
echo [1] OK

echo [2] Testing Python...
venv\Scripts\python.exe --version
if errorlevel 1 ( echo ERROR: Python failed! & pause & exit /b 1 )
echo [2] OK

echo [3] Testing core imports...
venv\Scripts\python.exe -c "import streamlit, sqlalchemy, config, app_logger, security, auth_gate; print('All core imports OK')"
if errorlevel 1 (
    echo ERROR: Import check failed. Run:
    echo   venv\Scripts\pip install --extra-index-url https://download.pytorch.org/whl/cpu -r requirements.txt
    pause
    exit /b 1
)
echo [3] OK

echo [4] Launching AI Photo Manager on http://localhost:8501 ...
echo      Press Ctrl+C to stop.
echo.
venv\Scripts\python.exe -m streamlit run app.py --server.headless true --server.address localhost
echo.
echo App exited with code %errorlevel%
pause
