@echo off
rem Otkrivanje veze sa BIRPIS-om - samo citanje, podaci o pacijentima se maskiraju.
rem Pokretati uz odobrenje IT sluzbe, na racunaru koji je IT odredio.
chcp 65001 >nul
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Pokreni.ps1" %*
echo.
pause
