@echo off
REM Sinoptik - obuka modela diktata po korisniku (v0.51), na jacem racunaru, bez interneta.
REM Svaki korisnik dobija svoj model, samo iz svojih snimaka. Dnevnik: %PROGRAMDATA%\Sinoptik\obuka_diktata.log
REM Opcije:  --ako-treba        samo ako je obuka na redu (na 14 dana ili kada je administrator zatrazi)
REM          --korisnik IME     samo jedan korisnik
REM          --uredjaj auto, cuda ili cpu
REM          --osnova FOLDER    osnovni model (podrazumevano modeli\_obuka\whisper-large-v3)
REM          --suvo             samo pregled (sati snimaka po korisniku), bez obuke i brisanja
REM          --config FAJL      sinoptik.ini sa [baza]
setlocal
cd /d "%~dp0"
set "PAUZA=1"
for %%A in (%*) do if /i "%%~A"=="--ako-treba" set "PAUZA="
"%~dp0python\python.exe" "%~dp0main.py" --obuka-diktata %*
set "REZ=%ERRORLEVEL%"
if defined PAUZA pause
exit /b %REZ%
