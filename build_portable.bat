@echo off
REM Pravi prenosivu verziju (Python + paketi u folderu, bez instalacije): dist\Sinoptik-<verzija>-portable-win64.zip
REM Isto radi GitHub Actions (Windows) posle svakog push-a; tamo je rezultat artefakt. Python 3.11-3.14.
cd /d "%~dp0"
call tools\pick_python.bat || (echo Python nije spreman. & pause & exit /b 1)
call .venv\Scripts\activate.bat
python tools\check_python.py || (pause & exit /b 1)
python tools\portable\build_portable.py || (echo Pravljenje nije uspelo & pause & exit /b 1)
build\portable\Sinoptik\python\python.exe tools\portable\smoke_test.py || (echo Provera prenosive verzije nije prosla & pause & exit /b 1)
echo.
echo Gotovo: folder build\portable\Sinoptik i zip u dist\
pause
