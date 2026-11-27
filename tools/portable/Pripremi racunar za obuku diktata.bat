@echo off
REM Sinoptik - priprema jaci racunar za obuku modela diktata (v0.51; jednom, potreban je internet).
REM Instalira torch, transformers, peft, accelerate (i bitsandbytes ako moze) u python\ i preuzima osnovni model
REM openai/whisper-large-v3 (~3 GB) u modeli\_obuka\. Racunari za diktiranje ovo NE trebaju.
REM Bez NVIDIA graficke kartice:  "Pripremi racunar za obuku diktata.bat" --cpu
REM Proxy bolnice:                "Pripremi racunar za obuku diktata.bat" --proxy http://192.168.10.254:8080
setlocal
cd /d "%~dp0"
"%~dp0python\python.exe" "%~dp0pripremi_obuku.py" %*
pause
