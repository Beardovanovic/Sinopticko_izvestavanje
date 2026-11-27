@echo off
REM Sinoptik - preuzima lokalni jezicki model za "Prepisi mojim stilom" u modeli\predlog\ (jednom, potreban je internet; ~5 GB).
"%~dp0python\python.exe" "%~dp0preuzmi_model_predloga.py" %*
pause
