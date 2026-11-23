@echo off
REM Sinoptik - preuzima Whisper modele za diktiranje u folder modeli\ (jednom, potreban je internet; ~4,6 GB).
"%~dp0python\python.exe" "%~dp0preuzmi_model.py" %*
pause
