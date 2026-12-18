@echo off
cd /d "%~dp0"
rem Local: no crear faltas automaticas (en el servidor queda en 1).
set ASISTENCIA_FALTAS_AUTO=0
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" app.py
) else (
    python app.py
)
pause