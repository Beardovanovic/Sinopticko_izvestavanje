@echo off
REM Builds Sinoptik.exe (folder dist\Sinoptik). Uses Python 3.11-3.14 (tools\pick_python.bat).
cd /d "%~dp0"
call tools\pick_python.bat || (echo Python nije spreman. & pause & exit /b 1)
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip
python -m pip install --only-binary sqlcipher3-wheels -r requirements.txt || (echo Instalacija paketa nije uspela & pause & exit /b 1)
python -m pytest -q || (echo Testovi nisu prosli & pause & exit /b 1)
pyinstaller --noconfirm --windowed --name Sinoptik --add-data "protocols;protocols" --collect-all sqlcipher3 --collect-all rapidocr_onnxruntime main.py
copy /y tools\server_task.bat dist\Sinoptik\ >nul
copy /y tools\provera_mreze.bat dist\Sinoptik\ >nul
copy /y tools\sinoptik.ini.primer dist\Sinoptik\ >nul
copy /y docs\PILOT.md dist\Sinoptik\ >nul
copy /y docs\REGISTAR.md dist\Sinoptik\ >nul
echo.
echo Gotovo: dist\Sinoptik\Sinoptik.exe
pause
