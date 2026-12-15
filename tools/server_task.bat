@echo off
REM Sinoptik – noćna rezervna kopija na računaru sa bazom (server).
REM Pokrenuti JEDNOM, desni klik -> "Run as administrator", iz foldera u kome je Sinoptik.exe.
REM Zadatak radi svaki dan u 02:00 kao SYSTEM, i kada niko nije prijavljen.
cd /d "%~dp0"
if not exist "%~dp0Sinoptik.exe" (
    echo Sinoptik.exe nije pronadjen u %~dp0
    pause & exit /b 1
)
schtasks /Create /F /TN "Sinoptik\Rezervna kopija" /TR "\"%~dp0Sinoptik.exe\" --backup" /SC DAILY /ST 02:00 /RU SYSTEM /RL HIGHEST
if errorlevel 1 (
    echo Zadatak nije napravljen - pokrenite kao administrator.
    pause & exit /b 1
)
echo.
echo Probna kopija sada...
"%~dp0Sinoptik.exe" --backup
echo Rezultat je upisan u %PROGRAMDATA%\Sinoptik\sinoptik.log
type "%PROGRAMDATA%\Sinoptik\sinoptik.log"
pause
