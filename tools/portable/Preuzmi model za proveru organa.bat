@echo off
REM Sinoptik - preuzima model slike za proveru organa na fotografijama u modeli\organi\ (jednom, potreban je internet; ~89 MB).
REM Potreban je na Jakom racunaru (obuka); fotografije se nikada ne salju nikuda.
"%~dp0python\python.exe" "%~dp0preuzmi_model_organa.py" %*
pause
