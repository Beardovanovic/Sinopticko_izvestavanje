@echo off
REM Runs Sinoptik from source (for testing without building an .exe).
REM Packages are (re)installed on first start and whenever requirements.txt changes.
cd /d "%~dp0"
if not exist .venv (
    py -3 -m venv .venv || (echo Python 3.11+ nije instaliran - https://www.python.org & pause & exit /b 1)
)
call .venv\Scripts\activate.bat
fc /b requirements.txt .venv\requirements.installed >nul 2>&1
if errorlevel 1 (
    python -m pip install --upgrade pip
    python -m pip install -r requirements.txt || (echo Instalacija paketa nije uspela & pause & exit /b 1)
    copy /y requirements.txt .venv\requirements.installed >nul
)
python main.py %*
