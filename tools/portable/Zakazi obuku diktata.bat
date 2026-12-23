@echo off
REM Sinoptik - zakazuje obuku modela diktata na jacem racunaru (v0.51). Prenosiva verzija.
REM Pokrenuti JEDNOM, desni klik -> "Run as administrator", iz foldera prenosive verzije (posle
REM "Pripremi racunar za obuku diktata.bat"). Zadatak "Sinoptik\Obuka diktata" svaki dan u 22:00 proveri da li je
REM obuka na redu (na 14 dana ili kada je administrator zatrazi) i tada obucava; radi i kada niko nije prijavljen.
REM Podrazumevano radi kao SYSTEM (kljuc baze je zasticen za ceo racunar, SYSTEM ga cita). Ako je baza u
REM deljenom folderu kome SYSTEM ovog racunara nema pristup, navedite nalog sa pristupom:
REM     "Zakazi obuku diktata.bat" DOMEN\korisnik      (lozinka se unosi jednom)
REM Windows podrazumevano zaustavlja zadatak posle 72 sata; obuka na procesoru moze trajati duze.
setlocal
cd /d "%~dp0"
set "PY=%~dp0python\python.exe"
if not exist "%PY%" goto :nema_pythona
if not exist "%~dp0main.py" goto :nema_pythona
REM Zadatak radi sa punim pravima, pa folder programa smeju da menjaju samo administratori (v0.155).
"%PY%" -m sinoptik.netcheck --dozvole "%~dp0."
if errorlevel 2 goto :folder_nije_zasticen
set "NALOG=/RU SYSTEM"
if not "%~1"=="" set "NALOG=/RU "%~1" /RP *"
schtasks /Create /F /TN "Sinoptik\Obuka diktata" /TR "\"%PY%\" \"%~dp0main.py\" --obuka-diktata --ako-treba" /SC DAILY /ST 22:00 %NALOG% /RL HIGHEST
if errorlevel 1 goto :nije_napravljen
echo.
echo Zadatak "Sinoptik\Obuka diktata" je napravljen: svaki dan u 22:00, obuka kada je na redu.
echo Provera bez obuke (suvo):
"%PY%" "%~dp0main.py" --obuka-diktata --suvo
echo Dnevnik obuke: %PROGRAMDATA%\Sinoptik\obuka_diktata.log
pause
exit /b 0
:nema_pythona
echo Prenosiva verzija nije cela: nema python\python.exe ili main.py u %~dp0
pause
exit /b 1
:folder_nije_zasticen
echo.
echo Zadatak NIJE napravljen: folder programa nije zasticen (vidi poruku iznad).
pause
exit /b 1
:nije_napravljen
echo Zadatak nije napravljen - pokrenite kao administrator.
pause
exit /b 1
