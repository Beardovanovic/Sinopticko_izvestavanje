@echo off
REM Sinoptik - prenosiva verzija: pokrece program bez instaliranog Python-a (Python je u folderu python\).
start "" "%~dp0python\pythonw.exe" "%~dp0main.py" %*
