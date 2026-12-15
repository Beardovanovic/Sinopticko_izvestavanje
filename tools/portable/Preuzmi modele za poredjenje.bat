@echo off
REM Sinoptik - preuzima i modele dokucene za srpski, za Podesavanja - Poredjenje modela za diktiranje (~3 GB svaki).
"%~dp0python\python.exe" "%~dp0preuzmi_model.py" --kandidati %*
pause
