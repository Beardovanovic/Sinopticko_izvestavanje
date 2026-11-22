@echo off
REM Builds Sinoptik.exe (folder dist\Sinoptik). Requires Python 3.11+ from python.org.
cd /d "%~dp0"
if not exist .venv (
    py -3 -m venv .venv
)
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python -m pytest -q || (echo Testovi nisu prosli & pause & exit /b 1)
pyinstaller --noconfirm --windowed --name Sinoptik --add-data "protocols;protocols" --collect-all sqlcipher3 main.py
copy /y tools\server_task.bat dist\Sinoptik\ >nul
copy /y tools\provera_mreze.bat dist\Sinoptik\ >nul
copy /y tools\sinoptik.ini.primer dist\Sinoptik\ >nul
copy /y docs\PILOT.md dist\Sinoptik\ >nul
copy /y docs\REGISTAR.md dist\Sinoptik\ >nul
echo.
echo Gotovo: dist\Sinoptik\Sinoptik.exe
pause
