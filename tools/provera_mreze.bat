@echo off
REM Sinoptik – provera deljenog foldera pre pilota (ne dira bazu slučajeva).
REM   provera_mreze.bat                      proverava folder podešene baze
REM   provera_mreze.bat \\SERVER\Sinoptik     proverava zadati folder
REM Istovremeni rad: pokrenuti u ISTO vreme na 2-3 računara sa  /istovremeno  (traje 2 minuta), npr.
REM   provera_mreze.bat \\SERVER\Sinoptik /istovremeno
cd /d "%~dp0"
set FOLDER=%~1
set EXTRA=
if /i "%~1"=="/istovremeno" (set FOLDER=& set EXTRA=--trajanje 120)
if /i "%~2"=="/istovremeno" set EXTRA=--trajanje 120
if defined EXTRA echo Istovremena proba traje 2 minuta...
start "" /wait "%~dp0Sinoptik.exe" --provera %FOLDER% %EXTRA%
set RC=%errorlevel%
for /f "delims=" %%f in ('dir /b /od "%PROGRAMDATA%\Sinoptik\provera_%COMPUTERNAME%_*.txt" 2^>nul') do set LAST=%%f
if defined LAST (type "%PROGRAMDATA%\Sinoptik\%LAST%") else (echo Izveštaj nije napravljen - pogledajte %PROGRAMDATA%\Sinoptik\sinoptik.log)
echo.
if "%RC%"=="0" echo Sve provere su prosle.
if "%RC%"=="1" echo Ima upozorenja - pogledajte izvestaj iznad.
if "%RC%"=="2" echo GRESKA - folder nije spreman za zajednicku bazu.
echo Izvestaj: %PROGRAMDATA%\Sinoptik\%LAST%
pause
