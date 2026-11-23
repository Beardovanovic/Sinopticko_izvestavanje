@echo off
REM Sinoptik sa konzolom - isto kao Sinoptik.bat, ali poruke i greske ostaju vidljive u ovom prozoru.
REM Koristiti kada program ne krece ili za prijavu problema (prepisati ili slikati tekst iz prozora).
cd /d "%~dp0"
"%~dp0python\python.exe" "%~dp0main.py" %*
echo.
echo Program je zatvoren (izlazni kod %errorlevel%).
pause
