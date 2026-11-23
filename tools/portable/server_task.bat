@echo off
REM Sinoptik - nocna rezervna kopija na racunaru sa bazom (server). Prenosiva verzija.
REM Pokrenuti JEDNOM, desni klik -> "Run as administrator", iz foldera prenosive verzije.
REM Zadatak radi svaki dan u 02:00 kao SYSTEM, i kada niko nije prijavljen.
setlocal
cd /d "%~dp0"
set "PY=%~dp0python\python.exe"
if not exist "%PY%" goto :nema_pythona
if not exist "%~dp0main.py" goto :nema_pythona
schtasks /Create /F /TN "Sinoptik\Rezervna kopija" /TR "\"%PY%\" \"%~dp0main.py\" --backup" /SC DAILY /ST 02:00 /RU SYSTEM /RL HIGHEST
if errorlevel 1 goto :nije_napravljen
echo.
echo Probna kopija sada...
"%PY%" "%~dp0main.py" --backup
echo Rezultat je upisan u %PROGRAMDATA%\Sinoptik\sinoptik.log
type "%PROGRAMDATA%\Sinoptik\sinoptik.log"
pause
exit /b 0
:nema_pythona
echo Prenosiva verzija nije cela: nema python\python.exe ili main.py u %~dp0
pause
exit /b 1
:nije_napravljen
echo Zadatak nije napravljen - pokrenite kao administrator.
pause
exit /b 1
