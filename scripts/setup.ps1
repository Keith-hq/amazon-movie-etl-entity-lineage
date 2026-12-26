[CmdletBinding()]
param([string]$PythonExe = 'python')
$ErrorActionPreference = 'Stop'
$etlRoot = Split-Path -Parent $PSScriptRoot
Push-Location -LiteralPath $etlRoot
try {
    & $PythonExe -m venv .venv
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    & '.\.venv\Scripts\python.exe' -m pip install -r requirements.lock.txt
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    & '.\.venv\Scripts\python.exe' -m pytest -q
    exit $LASTEXITCODE
} finally { Pop-Location }
