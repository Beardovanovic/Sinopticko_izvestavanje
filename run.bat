@echo off
REM Runs Sinoptik from source (for testing without building an .exe).
REM Uses Python 3.11-3.14 (tools\pick_python.bat); packages are (re)installed on first start and whenever
REM requirements.txt changes.
cd /d "%~dp0"
call tools\pick_python.bat || (echo Python nije spreman. & pause & exit /b 1)
call .venv\Scripts\activate.bat
fc /b requirements.txt .venv\requirements.installed >nul 2>&1
if errorlevel 1 (
    python -m pip install --upgrade pip
    python -m pip install --only-binary sqlcipher3-wheels -r requirements.txt || (echo Instalacija paketa nije uspela & pause & exit /b 1)
    copy /y requirements.txt .venv\requirements.installed >nul
)
python main.py %*
