@echo off
REM Sinoptik - preuzima model GLM-OCR za trece citanje nalepnica preparata u modeli\ocr\ (jednom, potreban je internet; ~1,5 GB).
REM Na racunaru sa Nvidia grafickom kartom preuzima i verziju za karticu (CUDA, jos ~0,5 GB).
"%~dp0python\python.exe" "%~dp0preuzmi_model_nalepnica.py" %*
pause
