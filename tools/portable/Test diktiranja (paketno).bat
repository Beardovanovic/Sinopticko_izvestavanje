@echo off
REM Sinoptik - paketni test modela za diktiranje: folder sa Description1.txt... i Audio1... (podfolder po citacu: Reader1, Reader2...).
REM Rezultat: rezultati_diktiranja_<datum>.xlsx u tom folderu. Prekinut test se nastavlja gde je stao.
set "FOLDER=%~1"
if "%FOLDER%"=="" set /p "FOLDER=Prevucite ovde folder testa i pritisnite Enter: "
"%~dp0python\python.exe" -m sinoptik.dictation_batch "%FOLDER:"=%" %2 %3 %4 %5
pause
