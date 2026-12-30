@echo off
rem Regenera MANUAL_DE_USUARIO.docx (desde el .md) y MANUAL_DE_USUARIO.pdf (desde el .html).
cd /d "%~dp0"
echo Generando DOCX...
py -3.14 generar_docx.py
if errorlevel 1 (
  echo ERROR generando el DOCX. Verifique que python-docx este instalado ^(py -3.14 -m pip install python-docx^).
  pause
  exit /b 1
)
echo Generando PDF...
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0generar_pdf.ps1"
if errorlevel 1 (
  echo ERROR generando el PDF.
  pause
  exit /b 1
)
echo Listo: MANUAL_DE_USUARIO.docx y MANUAL_DE_USUARIO.pdf actualizados.
pause
exit /b 0
