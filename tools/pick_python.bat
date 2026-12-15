@echo off
REM Sinoptik – izbor Python-a za .venv (poziva se iz run.bat i build_windows.bat).
REM Paket za sifrovanje (sqlcipher3-wheels) ima gotove pakete samo za Python 3.11-3.14; za noviji Python
REM pip pokusava da ga kompajlira i to ne uspeva na Windows-u bez kompajlera. Zato .venv pravimo sa 3.14-3.11.
set PYV=
for %%v in (3.14 3.13 3.12 3.11) do (
    if not defined PYV (
        py -%%v -c "import sys" >nul 2>&1 && set PYV=%%v
    )
)
if not defined PYV (
    echo Nema Python-a 3.11 - 3.14. Instaliram Python 3.14 preko Python install manager-a...
    py install 3.14 && set PYV=3.14
)
if not defined PYV (
    echo Instalirajte Python 3.14 sa https://www.python.org/downloads/ i pokrenite ponovo.
    exit /b 1
)
if exist .venv\Scripts\python.exe (
    .venv\Scripts\python.exe -c "import sys; sys.exit(0 if (3, 11) <= sys.version_info[:2] <= (3, 14) else 1)" >nul 2>&1
    if errorlevel 1 (
        echo Postojeci .venv je napravljen sa nepodrzanim Python-om - pravim novi sa Python %PYV%...
        rmdir /s /q .venv
    )
)
if not exist .venv (
    py -%PYV% -m venv .venv || exit /b 1
)
exit /b 0
