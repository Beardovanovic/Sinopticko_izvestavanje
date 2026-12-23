@echo off
REM Sinoptik - zakazuje obuku provere organa na fotografijama na Jakom racunaru. Prenosiva verzija.
REM Pokrenuti JEDNOM, desni klik -> "Run as administrator", iz foldera prenosive verzije (posle
REM "Preuzmi model za proveru organa.bat"). Zadatak "Sinoptik\Obuka provere organa" svaki dan u 23:30 proveri da li
REM je obuka na redu (interval iz prozora Provera organa, podrazumevano na 14 dana, ili kada je administrator
REM zatrazi) i tada obucava; radi i kada niko nije prijavljen. U 23:30 da se ne poklopi sa obukom diktata (22:00).
REM Podrazumevano radi kao SYSTEM. Ako je baza u deljenom folderu kome SYSTEM ovog racunara nema pristup, navedite
REM nalog sa pristupom:
REM     "Zakazi obuku provere organa.bat" DOMEN\korisnik      (lozinka se unosi jednom)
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
schtasks /Create /F /TN "Sinoptik\Obuka provere organa" /TR "\"%PY%\" \"%~dp0main.py\" --obuka-organa --ako-treba" /SC DAILY /ST 23:30 %NALOG% /RL HIGHEST
if errorlevel 1 goto :nije_napravljen
echo.
echo Zadatak "Sinoptik\Obuka provere organa" je napravljen: svaki dan u 23:30, obuka kada je na redu.
echo Provera bez obuke (suvo):
"%PY%" "%~dp0main.py" --obuka-organa --suvo
echo Dnevnik obuke: %PROGRAMDATA%\Sinoptik\obuka_provere_organa.log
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
