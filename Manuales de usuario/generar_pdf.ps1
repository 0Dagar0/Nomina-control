# Regenera MANUAL_DE_USUARIO.pdf desde MANUAL_DE_USUARIO.html usando Edge/Chrome en modo headless.
# Uso: powershell -NoProfile -ExecutionPolicy Bypass -File .\generar_pdf.ps1
$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$html = Join-Path $here "MANUAL_DE_USUARIO.html"
$pdf = Join-Path $here "MANUAL_DE_USUARIO.pdf"
if (-not (Test-Path $html)) { Write-Error "No se encontro $html"; exit 1 }
$candidates = @(
    "C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    "C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    "C:\Program Files\Google\Chrome\Application\chrome.exe",
    "C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"
)
$exe = $candidates | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $exe) { Write-Error "No se encontro Edge ni Chrome para generar el PDF."; exit 1 }
$uri = ([System.Uri]$html).AbsoluteUri
$tag = [guid]::NewGuid().ToString("N")
$profileDir = Join-Path $env:TEMP ("manual-pdf-profile-" + $tag)
$tmpPdf = Join-Path $env:TEMP ("manual_pdf_" + $tag + ".pdf")
$argList = @(
    "--headless=new",
    "--disable-gpu",
    "--no-first-run",
    "--no-sandbox",
    "--user-data-dir=$profileDir",
    "--no-pdf-header-footer",
    "--print-to-pdf=$tmpPdf",
    $uri
)
$p = Start-Process -FilePath $exe -ArgumentList $argList -WindowStyle Hidden -PassThru -Wait
if (-not (Test-Path $tmpPdf)) { Write-Error "No se genero el PDF (codigo $($p.ExitCode))."; exit 1 }
Move-Item -Path $tmpPdf -Destination $pdf -Force
Write-Host "PDF regenerado: $pdf ($((Get-Item $pdf).Length) bytes)"
exit 0
